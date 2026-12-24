"""Command-line entry point for one-shot and continuous window capture.

Usage::

    # One-shot PNG capture (saves to backend/captures/)
    uv --directory backend run python -m app.capture "<part of the window title>"

    # Continuous dual-buffer smoke test
    uv --directory backend run python -m app.capture --watch "<part of the window title>" --duration 10
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from datetime import datetime

from app.capture import (
    CAPTURES_DIR,
    CaptureConfig,
    CaptureError,
    ProcessCapture,
    capture_one_frame,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.capture",
        description="Capture a single PNG frame or watch a window continuously.",
    )
    parser.add_argument(
        "window_name",
        nargs="?",
        help="Part of the target window title (substring match).",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Run continuous dual-buffer capture in a worker process and print live stats.",
    )
    parser.add_argument(
        "--hwnd",
        type=int,
        default=None,
        help="Win32 window handle (HWND) to watch instead of window_name.",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=10.0,
        help="Seconds to run --watch (0 runs until Ctrl+C or window close). Default: 10.",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=4.0,
        help="Target capture FPS for the frame buffer. Default: 4.0.",
    )
    parser.add_argument(
        "--video-fps",
        type=float,
        default=2.0,
        help="Target FPS stored in the rolling video buffer. Default: 2.0.",
    )
    parser.add_argument(
        "--video-seconds",
        type=float,
        default=15.0,
        help="Rolling video buffer duration in seconds. Default: 15.0.",
    )
    parser.add_argument(
        "--max-side",
        type=int,
        default=1280,
        help="Maximum frame side in pixels for both buffers. Default: 1280.",
    )
    parser.add_argument(
        "--startup-timeout",
        type=float,
        default=5.0,
        help="Seconds to wait for the first frame during startup. Default: 5.0.",
    )
    parser.add_argument(
        "--save",
        action="store_true",
        help="Save the newest captured frame as a PNG in backend/captures/ before exit.",
    )
    parser.add_argument(
        "--save-mp4",
        action="store_true",
        help="Export the rolling video buffer as an MP4 in backend/captures/ before exit.",
    )
    parser.add_argument(
        "--mp4-seconds",
        type=float,
        default=None,
        help="Seconds of rolling video to include with --save-mp4 (defaults to --video-seconds).",
    )
    return parser


def _run_one_shot(window_name: str) -> None:
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    output_path = CAPTURES_DIR / f"{datetime.now():%Y%m%d-%H%M%S}.png"
    width, height = capture_one_frame(window_name, output_path)
    print(f"Saved a {width}x{height} frame to {output_path}")


async def _run_watch(arguments: argparse.Namespace) -> None:
    if arguments.duration < 0:
        raise ValueError("--duration must be 0 (indefinite) or positive.")

    config = CaptureConfig(
        window_name=arguments.window_name,
        window_hwnd=arguments.hwnd,
        capture_fps=arguments.fps,
        frame_max_side=arguments.max_side,
        video_fps=arguments.video_fps,
        video_seconds=arguments.video_seconds,
        video_max_side=arguments.max_side,
    )

    capture_session = ProcessCapture(config)
    start_started_at = time.perf_counter()
    await capture_session.start(startup_timeout_seconds=arguments.startup_timeout)
    start_elapsed_ms = (time.perf_counter() - start_started_at) * 1000.0

    last_frame = None
    read_latencies_ms: list[float] = []

    try:
        initial_stats = await capture_session.stats()
        shared_memory_mib = initial_stats.get("shared_memory_bytes", 0) / (1024 * 1024)
        print(
            f"Started capture worker pid={capture_session.pid} in {start_elapsed_ms:.0f} ms "
            f"(shared_memory={shared_memory_mib:.2f} MiB, target={config.capture_fps:.1f} FPS, "
            f"video={config.video_fps:.1f} FPS / {config.video_seconds:.0f}s)"
        )

        watch_started_at = time.monotonic()
        tick = 0
        while True:
            read_started_at = time.perf_counter()
            frame = capture_session.latest_frame()
            read_elapsed_ms = (time.perf_counter() - read_started_at) * 1000.0
            if frame is not None:
                last_frame = frame
                read_latencies_ms.append(read_elapsed_ms)

            worker_stats = await capture_session.stats()
            elapsed_seconds = time.monotonic() - watch_started_at
            uptime_seconds = max(float(worker_stats.get("uptime_seconds", 0.0)), 1e-6)
            observed_fps = float(worker_stats.get("frames_captured", 0)) / uptime_seconds
            video_frame_count = int(worker_stats.get("video_frame_count", 0))
            video_duration_seconds = float(
                worker_stats.get("video_duration_seconds", 0.0)
            )
            video_mib = int(worker_stats.get("video_total_bytes", 0)) / (1024 * 1024)

            if frame is not None:
                frame_summary = f"sequence={frame.sequence:>4} | {frame.width}x{frame.height}"
            else:
                frame_summary = "sequence=None |   -x-"

            print(
                f"t={elapsed_seconds:5.1f}s | {frame_summary} | read={read_elapsed_ms:5.2f}ms | "
                f"observed_fps={observed_fps:4.1f} | video={video_frame_count:>2}f "
                f"({video_duration_seconds:4.1f}s, {video_mib:.2f} MiB) | "
                f"alive={capture_session.is_alive} | closed={capture_session.window_closed}",
                flush=True,
            )

            if capture_session.window_closed:
                recent_frames = await capture_session.recent_frames(5.0)
                print(
                    f"Target window closed; final 5s video buffer still holds "
                    f"{len(recent_frames)} frame(s)."
                )
                break

            if arguments.duration > 0 and elapsed_seconds >= arguments.duration:
                break

            tick += 1
            wake_at = watch_started_at + tick
            if arguments.duration > 0:
                wake_at = min(wake_at, watch_started_at + arguments.duration)
            while not capture_session.window_closed:
                remaining_seconds = wake_at - time.monotonic()
                if remaining_seconds <= 0:
                    break
                await asyncio.sleep(min(0.1, remaining_seconds))

        if arguments.save and last_frame is not None:
            import cv2

            CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
            output_path = CAPTURES_DIR / f"watch-{datetime.now():%Y%m%d-%H%M%S}.png"
            cv2.imwrite(str(output_path), last_frame.image_bgr)
            print(
                f"Saved newest frame ({last_frame.width}x{last_frame.height}, "
                f"sequence={last_frame.sequence}) to {output_path}"
            )

        if arguments.save_mp4:
            clip_seconds = (
                config.video_seconds
                if arguments.mp4_seconds is None
                else arguments.mp4_seconds
            )
            mp4_started_at = time.perf_counter()
            clip = await capture_session.recent_mp4(clip_seconds)
            mp4_elapsed_ms = (time.perf_counter() - mp4_started_at) * 1000.0
            CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
            mp4_path = CAPTURES_DIR / f"watch-{datetime.now():%Y%m%d-%H%M%S}.mp4"
            mp4_path.write_bytes(clip.mp4_bytes)
            print(
                f"Saved MP4 clip ({clip.width}x{clip.height}, {clip.frame_count} frames, "
                f"{clip.duration_seconds:.1f}s, {clip.fps:.1f} FPS, "
                f"{len(clip.mp4_bytes) / 1024:.0f} KB, muxed in {mp4_elapsed_ms:.0f} ms) "
                f"to {mp4_path}"
            )
    finally:
        stop_started_at = time.perf_counter()
        await capture_session.stop()
        stop_elapsed_ms = (time.perf_counter() - stop_started_at) * 1000.0
        average_read_ms = (
            sum(read_latencies_ms) / len(read_latencies_ms)
            if read_latencies_ms
            else 0.0
        )
        print(
            f"Stopped capture cleanly in {stop_elapsed_ms:.0f} ms "
            f"(alive={capture_session.is_alive}, average_read={average_read_ms:.3f} ms)."
        )


def main(argv: list[str] | None = None) -> None:
    parser = _build_parser()
    arguments = parser.parse_args(argv)

    if not arguments.watch:
        if not arguments.window_name or arguments.hwnd is not None:
            print(
                "Usage: uv --directory backend run python -m app.capture "
                '"<part of the window title>"\n'
                "   or: uv --directory backend run python -m app.capture "
                '--watch "<part of the window title>" [--duration 10] [--save]'
            )
            raise SystemExit(1)
        _run_one_shot(arguments.window_name)
        return

    try:
        asyncio.run(_run_watch(arguments))
    except KeyboardInterrupt:
        print("Interrupted; capture worker stopped.")
    except (CaptureError, ValueError) as error:
        print(f"Capture error: {error}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
