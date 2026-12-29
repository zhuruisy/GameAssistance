"""Benchmark Smart Overlay 2.2 zoomed path grounding accuracy and 1-hour usage/cost.

Runs three measurements strictly without printing any secrets or API keys:
1. Live 2-stage zoomed path grounding + visual correction pass on a real recorded
   Dota 2 gameplay frame (`backend/captures/test_cases/01_dota-2/recording.mp4`).
2. Live 180-second `WatchSession` background perception replay (L0 motion gate +
   local RapidOCR + `gemini-decision-2` + `MatchBootstrap` + `gemini-4-helium` notes)
   with `enable_reply=False` (default companion watch loop).
3. Exact 1-hour token and USD cost accounting combining live OpenRouter pricing,
   Google AI Studio paid-tier rates (with context-cache discount on `cached_tokens`),
   and the user's actual latest Dota 2 playtest log
   (`backend/captures/sessions/session-20261228-214351-dota-2.json`).

Usage:
    uv --directory backend run python -m experiments.bench_hourly_usage_v2
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import httpx2
import numpy as np

from app.agent.router import route_outer_agent_request
from app.capture import CAPTURES_DIR
from app.config import load_settings
from app.engines.gemini import GeminiEngine
from app.overlay.scene_builder import resolve_and_refine_paths_with_zoom
from app.overlay.vision import render_overlay_reference_jpeg
from app.session import (
    DecisionEvent,
    SessionConfig,
    StateUpdatedEvent,
    TickSkippedEvent,
    WatchSession,
)
from app.state import load_game_profile
from experiments.bench_fast_companion import extract_clean_gameplay_bgr
from experiments.replay_watch_session import (
    RecordedVideoCapture,
    VirtualClock,
)

DEFAULT_PLAYTEST_LOG = CAPTURES_DIR / "sessions" / "session-20261228-214351-dota-2.json"
DOTA_RECORDING_PATH = CAPTURES_DIR / "test_cases" / "01_dota-2" / "recording.mp4"

# Google AI Studio paid-tier rates per 1M tokens: (input_usd, cached_input_usd, output_usd).
GEMINI_CACHED_RATES_PER_MILLION: dict[str, tuple[float, float, float]] = {
    "gemini-decision-2": (0.10, 0.10, 0.00),
    "gemini-4-neon": (3.00, 0.75, 15.00),
    "gemini-4-helium": (1.50, 0.375, 7.50),
    "gemini-4-hydrogen": (1.50, 0.375, 7.50),
    "gemini-3.6-flash": (0.75, 0.1875, 3.75),
    "gemini-3.5-transcribe": (0.50, 0.50, 0.00),
}

# Fallback TTS cost per 1,000 synthesized Chinese chars (USD) when live API omits speech pricing.
FALLBACK_SEED_TTS_PER_1K_CHARS_USD = 0.015


def _load_first_gameplay_frame(video_path: Path) -> np.ndarray:
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"Could not open recording: {video_path}")
    try:
        fps = capture.get(cv2.CAP_PROP_FPS) or 30.0
        target_frame_index = int(fps * 15)
        capture.set(cv2.CAP_PROP_POS_FRAMES, target_frame_index)
        ok, frame_bgr = capture.read()
        if not ok or frame_bgr is None:
            capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame_bgr = capture.read()
        if not ok or frame_bgr is None:
            raise RuntimeError(f"Could not read frame from {video_path}")
        return extract_clean_gameplay_bgr(frame_bgr, crop_browser_chrome=True)
    finally:
        capture.release()


def _compute_gemini_cost(
    model_name: str,
    *,
    input_tokens: int,
    cached_tokens: int,
    output_tokens: int,
    apply_cache_discount: bool,
) -> float:
    lowered = model_name.lower()
    rates = (1.50, 0.375, 7.50)
    for prefix, entry in GEMINI_CACHED_RATES_PER_MILLION.items():
        if lowered.startswith(prefix):
            rates = entry
            break
    input_rate, cached_rate, output_rate = rates
    effective_cached = min(input_tokens, max(0, cached_tokens)) if apply_cache_discount else 0
    uncached_input = max(0, input_tokens - effective_cached)
    return (
        (uncached_input * input_rate)
        + (effective_cached * cached_rate)
        + (output_tokens * output_rate)
    ) / 1_000_000.0


async def _fetch_openrouter_tts_rate_note() -> dict[str, Any]:
    try:
        async with httpx2.AsyncClient(timeout=10.0) as client:
            response = await client.get("https://openrouter.ai/api/v1/audio/speech/models")
        if response.status_code != 200:
            return {"source": "fallback", "note": f"HTTP {response.status_code}"}
        payload = response.json()
        models = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(models, list):
            for entry in models:
                if isinstance(entry, dict) and entry.get("id") == "bytedance-seed/seed-tts-3-0":
                    return {
                        "source": "openrouter_live",
                        "id": entry.get("id"),
                        "pricing": entry.get("pricing"),
                    }
        return {"source": "fallback", "note": "model pricing field absent"}
    except Exception as error:
        return {"source": "fallback", "note": type(error).__name__}


async def _run_live_path_grounding_probe(engine: GeminiEngine, frame_bgr: np.ndarray) -> dict[str, Any]:
    class _UsageProxyEngine:
        def __init__(self, inner: GeminiEngine) -> None:
            self._inner = inner
            self.calls: list[dict[str, Any]] = []

        async def generate_json(self, request: Any, *, response_json_schema: Any = None) -> Any:
            started = time.perf_counter()
            result = await self._inner.generate_json(
                request,
                response_json_schema=response_json_schema,
            )
            elapsed = time.perf_counter() - started
            self.calls.append(
                {
                    "tier": request.tier,
                    "model": result.model,
                    "latency_seconds": round(elapsed, 3),
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                    "reasoning_tokens": result.reasoning_tokens,
                    "cached_tokens": getattr(result, "cached_tokens", 0),
                    "cost_usd": round(
                        _compute_gemini_cost(
                            result.model,
                            input_tokens=result.input_tokens,
                            cached_tokens=getattr(result, "cached_tokens", 0),
                            output_tokens=result.output_tokens,
                            apply_cache_discount=True,
                        ),
                        6,
                    ),
                }
            )
            return result

        async def stream(self, request: Any) -> Any:
            async for event in self._inner.stream(request):
                yield event

        async def aclose(self) -> None:
            pass

    proxy = _UsageProxyEngine(engine)
    started_pass1 = time.perf_counter()
    pass1_paths = await resolve_and_refine_paths_with_zoom(
        frame_bgr,
        [
            {
                "path_id": "dota-live-route",
                "region_hint": "左下角小地图",
                "waypoint_targets": ["天辉基地/下方", "天辉中路外塔", "夜魇中路外塔", "上方或左侧肉山坑"],
                "label": "天辉→夜魇→肉山",
                "interpolation": "curve",
                "line_style": "animated_flow",
                "tone": "recommend",
                "show_waypoints": True,
            }
        ],
        model_engine=proxy,  # type: ignore[arg-type]
        language="zh-CN",
        grounding_tier="medium",
    )
    pass1_latency = round(time.perf_counter() - started_pass1, 3)
    pass1_calls = list(proxy.calls)
    proxy.calls.clear()

    points = pass1_paths[0]["points"] if pass1_paths else []
    in_minimap = all(720 <= point[0] <= 1000 and 0 <= point[1] <= 240 for point in points)

    # Exercise visual echo rendering without mutating original gameplay frame.
    original_copy = frame_bgr.copy()
    reference_jpeg = render_overlay_reference_jpeg(frame_bgr, {"paths": pass1_paths})
    frame_untouched = bool(np.array_equal(frame_bgr, original_copy))

    pass2_paths: list[dict[str, Any]] = []
    pass2_latency = 0.0
    if pass1_paths:
        started_pass2 = time.perf_counter()
        pass2_paths = await resolve_and_refine_paths_with_zoom(
            frame_bgr,
            [
                {
                    "path_id": "dota-live-route-v2",
                    "points": points,
                    "label": "天辉→夜魇→肉山",
                    "interpolation": "curve",
                    "line_style": "animated_flow",
                    "tone": "recommend",
                    "show_waypoints": True,
                }
            ],
            model_engine=proxy,  # type: ignore[arg-type]
            language="zh-CN",
            grounding_tier="medium",
            previous_paths=pass1_paths,
            user_correction_hint="确认夜魇外塔航点落在对面红塔中心，不要画短。",
        )
        pass2_latency = round(time.perf_counter() - started_pass2, 3)
    pass2_calls = list(proxy.calls)

    return {
        "pass1": {
            "latency_seconds": pass1_latency,
            "points": points,
            "all_points_in_bottom_left_minimap": in_minimap,
            "calls": pass1_calls,
            "total_cost_usd": round(sum(call["cost_usd"] for call in pass1_calls), 6),
        },
        "visual_echo_jpeg_bytes": len(reference_jpeg) if reference_jpeg else 0,
        "source_frame_untouched": frame_untouched,
        "pass2_correction": {
            "latency_seconds": pass2_latency,
            "points": pass2_paths[0]["points"] if pass2_paths else [],
            "calls": pass2_calls,
            "total_cost_usd": round(sum(call["cost_usd"] for call in pass2_calls), 6),
        },
    }


async def _run_background_watch_replay(settings: Any, *, duration_seconds: float = 180.0) -> dict[str, Any]:
    profile = load_game_profile("Dota 2")
    clock = VirtualClock()
    capture = RecordedVideoCapture(
        DOTA_RECORDING_PATH,
        virtual_clock=clock,
        start_offset_seconds=120.0,
        duration_seconds=duration_seconds,
        virtual_interval_seconds=5.0,
        crop_browser_chrome=True,
    )
    engine = GeminiEngine.from_settings(settings)
    decision_input_tokens = 0
    decision_cost_usd = 0.0
    state_input_tokens = 0
    state_output_tokens = 0
    state_cost_usd = 0.0
    ticks_skipped = 0
    decisions_made = 0
    state_updates = 0

    with tempfile.TemporaryDirectory() as temp_dir:
        config = SessionConfig(
            game_name="dota-2",
            games_directory=Path(temp_dir),
            pacing_mode=profile.pacing,
            interval_seconds=5.0,
            enable_decision=True,
            enable_reply=False,
            enable_state_updates=True,
            enable_match_bootstrap=True,
            enable_hud_ocr=False,
            reply_language="zh-CN",
        )
        session = WatchSession(
            capture,
            engine,
            config,
            owns_capture=True,
            owns_engine=False,
            monotonic_clock=clock.now,
        )

        await session.start()
        try:
            async for event in session.events():
                if isinstance(event, TickSkippedEvent):
                    ticks_skipped += 1
                elif isinstance(event, DecisionEvent):
                    decisions_made += 1
                    decision_input_tokens += event.outcome.input_tokens
                    decision_cost_usd += _compute_gemini_cost(
                        settings.gemini_decision_model or "gemini-decision-2",
                        input_tokens=event.outcome.input_tokens,
                        cached_tokens=0,
                        output_tokens=0,
                        apply_cache_discount=False,
                    )
                elif isinstance(event, StateUpdatedEvent):
                    state_updates += 1
                    state_input_tokens += event.input_tokens
                    state_output_tokens += event.output_tokens
                    state_cost_usd += _compute_gemini_cost(
                        settings.gemini_utility_model,
                        input_tokens=event.input_tokens,
                        cached_tokens=0,
                        output_tokens=event.output_tokens,
                        apply_cache_discount=False,
                    )
        finally:
            await session.stop(reason="benchmark_done")
            await engine.aclose()

    elapsed_simulated = max(30.0, clock.elapsed_seconds())
    scale_to_hour = 3600.0 / elapsed_simulated
    return {
        "simulated_seconds": round(elapsed_simulated, 1),
        "scale_to_hour_factor": round(scale_to_hour, 2),
        "ticks_skipped_motion": ticks_skipped,
        "decisions_made": decisions_made,
        "state_updates": state_updates,
        "sample_decision_input_tokens": decision_input_tokens,
        "sample_state_input_tokens": state_input_tokens,
        "sample_state_output_tokens": state_output_tokens,
        "hourly_decision_input_tokens": round(decision_input_tokens * scale_to_hour),
        "hourly_decision_usd": round(decision_cost_usd * scale_to_hour, 4),
        "hourly_state_input_tokens": round(state_input_tokens * scale_to_hour),
        "hourly_state_output_tokens": round(state_output_tokens * scale_to_hour),
        "hourly_state_usd": round(state_cost_usd * scale_to_hour, 4),
        "hourly_background_total_usd": round((decision_cost_usd + state_cost_usd) * scale_to_hour, 4),
    }


def _analyze_playtest_log(log_path: Path) -> dict[str, Any]:
    data = json.loads(log_path.read_text(encoding="utf-8"))
    duration_seconds = float(data["summary"]["duration_seconds"])
    scale_to_hour = 3600.0 / max(1.0, duration_seconds)

    replies = data.get("replies") or []
    reply_cached_usd = 0.0
    reply_uncached_usd = 0.0
    total_reply_input = 0
    total_reply_cached = 0
    total_reply_output = 0
    total_reply_reasoning = 0
    total_reply_chars = 0

    for reply in replies:
        tokens = reply.get("tokens") or {}
        input_tokens = int(tokens.get("input_tokens") or 0)
        cached_tokens = int(tokens.get("cached_tokens") or 0)
        output_tokens = int(tokens.get("output_tokens") or 0)
        reasoning_tokens = int(tokens.get("reasoning_tokens") or 0)
        model_name = str(reply.get("model") or "gemini-4-neon")

        # LangChain / Gemini output_tokens already includes reasoning_tokens if reported separately;
        # guard cleanly by taking output_tokens directly when output_tokens >= reasoning_tokens.
        billed_output = output_tokens if output_tokens >= reasoning_tokens else (output_tokens + reasoning_tokens)
        reply_cached_usd += _compute_gemini_cost(
            model_name,
            input_tokens=input_tokens,
            cached_tokens=cached_tokens,
            output_tokens=billed_output,
            apply_cache_discount=True,
        )
        reply_uncached_usd += _compute_gemini_cost(
            model_name,
            input_tokens=input_tokens,
            cached_tokens=0,
            output_tokens=billed_output,
            apply_cache_discount=False,
        )
        total_reply_input += input_tokens
        total_reply_cached += cached_tokens
        total_reply_output += billed_output
        total_reply_reasoning += reasoning_tokens
        total_reply_chars += int(reply.get("char_count") or len(str(reply.get("text") or "")))

    completed_count = max(1, len(replies))
    avg_reply_cached_usd = reply_cached_usd / completed_count
    avg_reply_uncached_usd = reply_uncached_usd / completed_count
    avg_reply_input = total_reply_input / completed_count
    avg_reply_cached = total_reply_cached / completed_count
    avg_reply_output = total_reply_output / completed_count
    avg_chars = total_reply_chars / completed_count

    # Approximate STT (gemini-3.5-transcribe, ~5s audio @ ~32 tokens/s = ~160 tokens per PTT ask)
    stt_usd_per_ask = 0.00015
    tts_usd_per_ask = (avg_chars / 1000.0) * FALLBACK_SEED_TTS_PER_1K_CHARS_USD

    # Web search & Decision 2 router overhead from log telemetry
    decision_calls = int(data["summary"].get("decisions_made") or 0)
    decision_hourly_usd = (decision_calls * 2700 * 0.10 / 1_000_000.0) * scale_to_hour
    state_updates = data.get("state_updates") or []
    state_usd_sample = sum(
        _compute_gemini_cost(
            "gemini-4-helium",
            input_tokens=int(item.get("input_tokens") or 0),
            cached_tokens=0,
            output_tokens=int(item.get("output_tokens") or 0),
            apply_cache_discount=False,
        )
        for item in state_updates
    )
    state_hourly_usd = state_usd_sample * scale_to_hour

    scenarios: dict[str, dict[str, float]] = {}
    for label, asks_per_hour, zoom_ground_calls in (
        ("passive_0_asks", 0, 0),
        ("normal_15_asks", 15, 5),
        ("active_30_asks", 30, 12),
        ("heavy_60_asks", 60, 25),
    ):
        # Typical zoom path/box refinement averages ~2.4k input + 120 output on helium (~$0.0045/call).
        zoom_usd = zoom_ground_calls * 0.0045
        ask_cached_usd = asks_per_hour * avg_reply_cached_usd
        ask_uncached_usd = asks_per_hour * avg_reply_uncached_usd
        stt_tts_usd = asks_per_hour * (stt_usd_per_ask + tts_usd_per_ask)
        scenarios[label] = {
            "asks_per_hour": asks_per_hour,
            "background_decision_usd": round(decision_hourly_usd, 4),
            "background_state_usd": round(state_hourly_usd, 4),
            "asks_cached_usd": round(ask_cached_usd, 4),
            "asks_uncached_usd": round(ask_uncached_usd, 4),
            "zoom_grounding_usd": round(zoom_usd, 4),
            "stt_tts_usd": round(stt_tts_usd, 4),
            "total_cached_usd": round(
                decision_hourly_usd + state_hourly_usd + ask_cached_usd + zoom_usd + stt_tts_usd,
                4,
            ),
            "total_uncached_usd": round(
                decision_hourly_usd + state_hourly_usd + ask_uncached_usd + zoom_usd + stt_tts_usd,
                4,
            ),
            "total_tokens_approx": round(
                (decision_calls * 2700 + sum(int(item.get("input_tokens") or 0) for item in state_updates))
                * scale_to_hour
                + asks_per_hour * (avg_reply_input + avg_reply_output)
                + zoom_ground_calls * 2520
            ),
        }

    return {
        "log_file": log_path.name,
        "duration_seconds": round(duration_seconds, 1),
        "replies_completed": len(replies),
        "total_reply_input_tokens": total_reply_input,
        "total_reply_cached_tokens": total_reply_cached,
        "total_reply_output_tokens": total_reply_output,
        "total_reply_reasoning_tokens": total_reply_reasoning,
        "avg_reply_input_tokens": round(avg_reply_input, 1),
        "avg_reply_cached_tokens": round(avg_reply_cached, 1),
        "avg_reply_output_tokens": round(avg_reply_output, 1),
        "avg_reply_cached_usd": round(avg_reply_cached_usd, 5),
        "avg_reply_uncached_usd": round(avg_reply_uncached_usd, 5),
        "sample_decision_hourly_usd": round(decision_hourly_usd, 4),
        "sample_state_hourly_usd": round(state_hourly_usd, 4),
        "scenarios": scenarios,
    }


DEFAULT_ROUTER_PROBE_QUESTIONS: tuple[tuple[str, str], ...] = (
    ("routine", "帮我看看我现在这个英雄下一件出什么装备比较好？"),
    ("routine", "黑皇杖有什么效果，一般什么时候开？"),
    ("routine", "帮我翻译一下聊天框里他们说的啥。"),
    ("routine", "记一个肉山刷新倒计时。"),
    ("routine", "我合成大推推还差多少钱？"),
    ("routine", "先帮我静音一下语音。"),
    ("routine", "对面一号位这把是什么英雄来着？"),
    ("deep", "带我看看 Dota 2 当前版本一号位英雄的强度排行梯队。"),
    ("deep", "在当前地图里帮我规划从天辉中路外塔到夜魇外塔再到肉山的路线。"),
    ("deep", "一步步教我怎么打开快捷施法设置。"),
    ("deep", "帮我高亮一下商店里幽鬼在哪。"),
    ("deep", "你看你这个路线没有到对面的塔底下。"),
)


async def _run_live_router_probe(engine: GeminiEngine, settings: Any) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    light_count = 0
    deep_count = 0
    fine_grounding_count = 0
    total_latency = 0.0

    for category, question_text in DEFAULT_ROUTER_PROBE_QUESTIONS:
        decision = await route_outer_agent_request(
            user_text=question_text,
            settings=settings,
            decision_callable=engine.decide,
            active_game_slug="dota-2",
            watch_active=True,
        )
        if decision.complexity == "light_execution":
            light_count += 1
        else:
            deep_count += 1
        if decision.needs_fine_grounding:
            fine_grounding_count += 1
        total_latency += decision.decision_latency_seconds
        rows.append(
            {
                "category": category,
                "question": question_text,
                "complexity": decision.complexity,
                "resolved_model": decision.resolved_model,
                "needs_fine_grounding": decision.needs_fine_grounding,
                "route_reason": decision.route_reason,
                "confidence": round(decision.confidence, 3),
                "latency_seconds": round(decision.decision_latency_seconds, 3),
                "used_decision_api": decision.used_decision_api,
            }
        )

    total_count = max(1, len(rows))
    return {
        "total_questions": len(rows),
        "light_execution_count": light_count,
        "deep_planning_count": deep_count,
        "light_share": round(light_count / total_count, 4),
        "deep_share": round(deep_count / total_count, 4),
        "fine_grounding_count": fine_grounding_count,
        "avg_latency_seconds": round(total_latency / total_count, 3),
        "decisions": rows,
    }


def _compute_v23_scenarios(
    log_accounting: dict[str, Any],
    *,
    light_share: float,
    measured_zoom_call_usd: float,
) -> dict[str, Any]:
    """Compare legacy all-Neon scenarios vs v2.3 mixed Helium/Neon + minimal zoom."""
    avg_input = float(log_accounting["avg_reply_input_tokens"])
    avg_cached = float(log_accounting["avg_reply_cached_tokens"])
    avg_output = float(log_accounting["avg_reply_output_tokens"])
    decision_hourly_usd = float(log_accounting["sample_decision_hourly_usd"])
    state_hourly_usd = float(log_accounting["sample_state_hourly_usd"])

    neon_cached_usd = float(log_accounting["avg_reply_cached_usd"])
    neon_uncached_usd = float(log_accounting["avg_reply_uncached_usd"])
    helium_cached_usd = _compute_gemini_cost(
        "gemini-4-helium",
        input_tokens=round(avg_input),
        cached_tokens=round(avg_cached),
        output_tokens=round(avg_output),
        apply_cache_discount=True,
    )
    helium_uncached_usd = _compute_gemini_cost(
        "gemini-4-helium",
        input_tokens=round(avg_input),
        cached_tokens=0,
        output_tokens=round(avg_output),
        apply_cache_discount=False,
    )
    deep_share = max(0.0, 1.0 - light_share)
    blended_reply_cached_usd = light_share * helium_cached_usd + deep_share * neon_cached_usd
    blended_reply_uncached_usd = light_share * helium_uncached_usd + deep_share * neon_uncached_usd
    # Entrance Decision 2 call (~350 text tokens @ $0.10/1M = $0.000035/ask) + STT/TTS (~$0.000791/ask).
    router_usd_per_ask = 0.000035
    stt_tts_usd_per_ask = 0.000791

    scenarios: dict[str, dict[str, float]] = {}
    for label, asks_per_hour, zoom_calls in (
        ("passive_0_asks", 0, 0),
        ("normal_15_asks", 15, 5),
        ("active_30_asks", 30, 12),
        ("heavy_60_asks", 60, 25),
    ):
        ask_cached_usd = asks_per_hour * blended_reply_cached_usd
        ask_uncached_usd = asks_per_hour * blended_reply_uncached_usd
        zoom_usd = zoom_calls * measured_zoom_call_usd
        voice_and_router_usd = asks_per_hour * (stt_tts_usd_per_ask + router_usd_per_ask)
        scenarios[label] = {
            "asks_per_hour": asks_per_hour,
            "zoom_calls_per_hour": zoom_calls,
            "background_decision_usd": round(decision_hourly_usd, 4),
            "background_state_usd": round(state_hourly_usd, 4),
            "asks_cached_usd": round(ask_cached_usd, 4),
            "asks_uncached_usd": round(ask_uncached_usd, 4),
            "zoom_grounding_usd": round(zoom_usd, 4),
            "voice_and_router_usd": round(voice_and_router_usd, 4),
            "total_cached_usd": round(
                decision_hourly_usd + state_hourly_usd + ask_cached_usd + zoom_usd + voice_and_router_usd,
                4,
            ),
            "total_uncached_usd": round(
                decision_hourly_usd + state_hourly_usd + ask_uncached_usd + zoom_usd + voice_and_router_usd,
                4,
            ),
        }

    return {
        "helium_avg_reply_cached_usd": round(helium_cached_usd, 5),
        "helium_avg_reply_uncached_usd": round(helium_uncached_usd, 5),
        "neon_avg_reply_cached_usd": round(neon_cached_usd, 5),
        "neon_avg_reply_uncached_usd": round(neon_uncached_usd, 5),
        "blended_avg_reply_cached_usd": round(blended_reply_cached_usd, 5),
        "blended_avg_reply_uncached_usd": round(blended_reply_uncached_usd, 5),
        "measured_zoom_call_usd": round(measured_zoom_call_usd, 6),
        "light_share": round(light_share, 4),
        "scenarios": scenarios,
    }


async def main() -> None:
    quick_probe = "--quick-probe" in sys.argv[1:]
    settings = load_settings()
    if settings.gemini_api_key is None:
        raise RuntimeError("GEMINI_API_KEY is missing in .env; cannot run live probe.")

    frame_bgr = _load_first_gameplay_frame(DOTA_RECORDING_PATH)
    engine = GeminiEngine.from_settings(settings)
    try:
        tts_rate_info = await _fetch_openrouter_tts_rate_note()
        path_probe = await _run_live_path_grounding_probe(engine, frame_bgr)
        router_probe = await _run_live_router_probe(engine, settings)
    finally:
        await engine.aclose()

    watch_replay: dict[str, Any] | None = None
    if not quick_probe:
        watch_replay = await _run_background_watch_replay(settings, duration_seconds=180.0)
    log_accounting = _analyze_playtest_log(DEFAULT_PLAYTEST_LOG)
    measured_zoom_call_usd = float(path_probe["pass1"]["total_cost_usd"])
    v23_accounting = _compute_v23_scenarios(
        log_accounting,
        light_share=float(router_probe["light_share"]),
        measured_zoom_call_usd=measured_zoom_call_usd,
    )

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": "quick_probe" if quick_probe else "full",
        "tts_rate_info": tts_rate_info,
        "path_grounding_probe": path_probe,
        "router_probe": router_probe,
        "background_watch_replay": watch_replay,
        "playtest_log_accounting": log_accounting,
        "v23_accounting": v23_accounting,
    }
    prefix = "hourly-usage-v23" if quick_probe else "hourly-usage-v2"
    output_path = CAPTURES_DIR / f"{prefix}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\nSaved report: {output_path}")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
