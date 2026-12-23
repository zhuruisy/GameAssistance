"""Minimal Python SSE client to inspect and control the FastAPI backend.

Usage::

    # 1. Start the FastAPI server in terminal A:
    uv --directory backend run uvicorn app.main:app --reload

    # 2. Subscribe to GET /api/events in terminal B:
    uv --directory backend run python -m experiments.check_api_stream

    # 3. Subscribe and start a dry-run session on a game window:
    uv --directory backend run python -m experiments.check_api_stream --start "The Bazaar" --dry-run

    # 4. Run one-shot remote control commands against an active server:
    uv --directory backend run python -m experiments.check_api_stream --action pause
    uv --directory backend run python -m experiments.check_api_stream --action resume
    uv --directory backend run python -m experiments.check_api_stream --action mute
    uv --directory backend run python -m experiments.check_api_stream --action cancel
    uv --directory backend run python -m experiments.check_api_stream --action stop
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import sys
from collections.abc import Sequence
from typing import Any

import httpx2

DEFAULT_BASE_URL = "http://127.0.0.1:8000"


def _configure_utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            with contextlib.suppress(OSError, ValueError):
                stream.reconfigure(encoding="utf-8", errors="replace")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.check_api_stream",
        description="Subscribe to GameAssistance SSE events and send control requests.",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"FastAPI server base URL (default: {DEFAULT_BASE_URL}).",
    )
    parser.add_argument(
        "--start",
        dest="window_name",
        default=None,
        help="Optionally POST /api/session/start for this window title substring after subscribing.",
    )
    parser.add_argument(
        "--hwnd",
        dest="window_hwnd",
        type=int,
        default=None,
        help="Optionally POST /api/session/start for this numeric window HWND after subscribing.",
    )
    parser.add_argument(
        "--game",
        dest="game_name",
        default=None,
        help="Optional explicit game name when using --start / --hwnd.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Pass dry_run=true when starting a session.",
    )
    parser.add_argument(
        "--no-tts",
        action="store_true",
        help="Pass enable_tts=false when starting a session.",
    )
    parser.add_argument(
        "--action",
        choices=("health", "session", "pause", "resume", "cancel", "mute", "stop"),
        default=None,
        help="Send one REST control/query request and exit without opening SSE.",
    )
    parser.add_argument(
        "--muted",
        choices=("true", "false"),
        default=None,
        help="Explicit mute boolean when using --action mute (omit to toggle).",
    )
    parser.add_argument(
        "--max-events",
        type=int,
        default=0,
        help="Exit cleanly after receiving N SSE events (0 = stream until Ctrl+C).",
    )
    parser.add_argument(
        "--stop-on-exit",
        action="store_true",
        help="Send POST /api/session/stop before exiting when started by this script.",
    )
    return parser


def _print_sse_event(
    event_id: str | None,
    event_type: str | None,
    raw_data: str,
) -> None:
    try:
        parsed = json.loads(raw_data)
    except json.JSONDecodeError:
        print(f"[id={event_id} event={event_type}] {raw_data}", flush=True)
        return

    payload = parsed.get("payload", {})
    if event_type == "reply_delta":
        sys.stdout.write(str(payload.get("text", "")))
        sys.stdout.flush()
        return

    if event_type == "reply_started":
        route = payload.get("route")
        tier = payload.get("tier")
        reply_id = payload.get("reply_id")
        print(f"\n[#{event_id} reply_started id={reply_id} {route}/{tier}] ", end="", flush=True)
        return

    if event_type == "reply_completed":
        ttft = payload.get("scene_to_first_text_seconds")
        total = payload.get("scene_to_done_seconds")
        model = payload.get("model")
        print(f"\n[#{event_id} reply_completed model={model} scene_ttft={ttft}s scene_total={total}s]", flush=True)
        return

    compact_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    print(f"[#{event_id} {event_type}] {compact_payload}", flush=True)


async def run_one_shot_action(
    client: httpx2.AsyncClient,
    arguments: argparse.Namespace,
) -> int:
    action: str = arguments.action
    if action == "health":
        response = await client.get("/api/health")
    elif action == "session":
        response = await client.get("/api/session")
    elif action == "mute":
        body: dict[str, Any] = {}
        if arguments.muted is not None:
            body["muted"] = arguments.muted == "true"
        response = await client.post("/api/session/mute", json=body)
    else:
        response = await client.post(f"/api/session/{action}")

    print(f"HTTP {response.status_code}")
    try:
        print(json.dumps(response.json(), ensure_ascii=False, indent=2))
    except ValueError:
        print(response.text)
    return 0 if response.is_success else 1


async def run_stream_client(arguments: argparse.Namespace) -> int:
    base_url = arguments.base_url.rstrip("/")
    timeout = httpx2.Timeout(connect=10.0, read=None, write=10.0, pool=10.0)

    async with httpx2.AsyncClient(base_url=base_url, timeout=timeout) as client:
        if arguments.action is not None:
            return await run_one_shot_action(client, arguments)

        should_start = (
            arguments.window_name is not None or arguments.window_hwnd is not None
        )
        started_by_client = False
        events_received = 0

        async def trigger_start() -> None:
            nonlocal started_by_client
            await asyncio.sleep(0.15)
            start_payload: dict[str, Any] = {
                "dry_run": arguments.dry_run,
                "enable_tts": not arguments.no_tts,
            }
            if arguments.window_name is not None:
                start_payload["window_name"] = arguments.window_name
            if arguments.window_hwnd is not None:
                start_payload["window_hwnd"] = arguments.window_hwnd
            if arguments.game_name is not None:
                start_payload["game_name"] = arguments.game_name

            response = await client.post("/api/session/start", json=start_payload)
            if response.is_success:
                started_by_client = True
                print(
                    f"[client] POST /api/session/start -> {response.status_code}",
                    flush=True,
                )
            else:
                print(
                    f"[client] POST /api/session/start failed ({response.status_code}): {response.text}",
                    file=sys.stderr,
                    flush=True,
                )

        start_task: asyncio.Task[None] | None = None
        try:
            print(f"[client] Connecting to {base_url}/api/events ...", flush=True)
            async with client.stream("GET", "/api/events") as response:
                if not response.is_success:
                    body_text = (await response.aread()).decode("utf-8", errors="replace")
                    print(
                        f"[client] GET /api/events failed ({response.status_code}): {body_text}",
                        file=sys.stderr,
                    )
                    return 1

                if should_start:
                    start_task = asyncio.create_task(trigger_start())

                current_id: str | None = None
                current_event: str | None = None
                data_lines: list[str] = []

                async for raw_line in response.aiter_lines():
                    if raw_line == "":
                        if data_lines:
                            _print_sse_event(
                                current_id,
                                current_event,
                                "\n".join(data_lines),
                            )
                            events_received += 1
                            if (
                                arguments.max_events > 0
                                and events_received >= arguments.max_events
                            ):
                                break
                        current_id = None
                        current_event = None
                        data_lines = []
                        continue

                    if raw_line.startswith(":"):
                        print(f"[sse comment] {raw_line}", flush=True)
                        continue

                    field_name, _, field_value = raw_line.partition(":")
                    if field_value.startswith(" "):
                        field_value = field_value[1:]
                    if field_name == "id":
                        current_id = field_value
                    elif field_name == "event":
                        current_event = field_value
                    elif field_name == "data":
                        data_lines.append(field_value)
        finally:
            if start_task is not None and not start_task.done():
                start_task.cancel()
                await asyncio.gather(start_task, return_exceptions=True)
            if arguments.stop_on_exit and started_by_client:
                with contextlib.suppress(Exception):
                    await client.post("/api/session/stop")
                    print("[client] POST /api/session/stop sent.", flush=True)

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    _configure_utf8_streams()
    parser = build_parser()
    arguments = parser.parse_args(argv)
    try:
        return asyncio.run(run_stream_client(arguments))
    except KeyboardInterrupt:
        print("\n[client] Disconnected.", flush=True)
        return 0
    except httpx2.HTTPError as error:
        print(f"[client] HTTP connection failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
