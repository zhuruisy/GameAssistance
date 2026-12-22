"""Record long, high-resolution screen-capture test cases from a YouTube Chrome window.

This standalone experiment script reuses ``app.capture.ProcessCapture`` (the
production dual-buffer independent worker) and streams frames directly into a
local H.264 MP4 file on disk via PyAV, alongside periodic lossless PNG keyframes
and a production-format 12-second ``VideoRingBuffer`` sample clip.

Modes:
    --daemon    Watch ``backend/captures/test_cases/_control/command.json`` and
                execute recording jobs sequentially without prompting per case.
    --one       Record a single test case directly from command-line flags.
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import ctypes.wintypes
import json
import os
import sys
import time
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any

import av
import cv2
import numpy as np

from app.capture import CAPTURES_DIR, CaptureConfig, CaptureError, ProcessCapture
from app.state import atomic_write_text, slugify_game_name

TEST_CASES_DIR = CAPTURES_DIR / "test_cases"
CONTROL_DIR = TEST_CASES_DIR / "_control"
COMMAND_PATH = CONTROL_DIR / "command.json"
STATUS_PATH = CONTROL_DIR / "status.json"
MANIFEST_PATH = TEST_CASES_DIR / "manifest.json"
README_PATH = TEST_CASES_DIR / "README.md"

CHROME_CLASS_NAME = "Chrome_WidgetWin_1"
DEFAULT_WINDOW_TITLE = "YouTube"
DEFAULT_CAPTURE_FPS = 4.0
DEFAULT_FRAME_MAX_SIDE = 2560
DEFAULT_VIDEO_FPS = 2.0
DEFAULT_VIDEO_SECONDS = 15.0
DEFAULT_VIDEO_MAX_SIDE = 1280
DEFAULT_JPEG_QUALITY = 80
DEFAULT_KEYFRAME_INTERVAL_SECONDS = 60.0
DEFAULT_SAMPLE_CLIP_SECONDS = 12.0
DEFAULT_POLL_INTERVAL_SECONDS = 0.05
DEFAULT_MOTION_CHECK_INTERVAL_SECONDS = 5.0
DEFAULT_STATUS_INTERVAL_SECONDS = 10.0
DEFAULT_DAEMON_POLL_SECONDS = 0.5
DEFAULT_DAEMON_IDLE_TIMEOUT_SECONDS = 1800.0
FROZEN_LUMA_DELTA_THRESHOLD = 0.3
MINIMUM_FREE_DISK_BYTES = 20 * 1024 * 1024 * 1024

# Win32 constants
SW_MAXIMIZE = 3
SW_RESTORE = 9
SM_CXSCREEN = 0
SM_CYSCREEN = 1
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
ES_KEEP_AWAKE = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED


def _enable_dpi_awareness() -> None:
    """Ensure Win32 metrics report physical pixels (e.g., 2560x1440)."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def _set_keep_awake(enabled: bool) -> None:
    """Prevent monitor blanking and sleep while capturing unattended."""
    flags = ES_KEEP_AWAKE if enabled else ES_CONTINUOUS
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except (AttributeError, OSError):
        pass


def _even_dimension(dimension: int) -> int:
    """H.264 yuv420p requires even width and height >= 2."""
    return max(2, dimension + (dimension & 1))


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _write_status(payload: dict[str, Any]) -> None:
    status_payload = dict(payload)
    status_payload["updated_at_iso"] = _iso_now()
    atomic_write_text(STATUS_PATH, json.dumps(status_payload, ensure_ascii=False, indent=2) + "\n")


def _check_free_disk_space(target_directory: Path) -> int:
    import shutil

    target_directory.mkdir(parents=True, exist_ok=True)
    free_bytes = shutil.disk_usage(target_directory).free
    if free_bytes < MINIMUM_FREE_DISK_BYTES:
        free_gib = free_bytes / (1024**3)
        raise RuntimeError(
            f"Free disk space ({free_gib:.2f} GiB) fell below the 20 GiB safety floor."
        )
    return free_bytes


def find_youtube_chrome_window(
    title_substring: str = DEFAULT_WINDOW_TITLE,
    *,
    maximize_if_windowed: bool = True,
) -> tuple[int, int, int, bool]:
    """Locate a visible Chrome window matching ``title_substring``.

    Privacy guardrail: non-matching window titles are never stored, logged,
    or returned.

    Returns ``(window_handle, width, height, is_fullscreen)``.
    """
    user32 = ctypes.windll.user32
    screen_width = int(user32.GetSystemMetrics(SM_CXSCREEN))
    screen_height = int(user32.GetSystemMetrics(SM_CYSCREEN))
    needle = title_substring.lower()

    matched_handles: list[tuple[int, int]] = []

    enum_callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM
    )

    def _on_window(window_handle: int, _parameter: int) -> bool:
        if not user32.IsWindowVisible(window_handle):
            return True

        class_buffer = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(window_handle, class_buffer, 128)
        if class_buffer.value != CHROME_CLASS_NAME:
            return True

        title_length = user32.GetWindowTextLengthW(window_handle)
        if title_length <= 0:
            return True

        title_buffer = ctypes.create_unicode_buffer(title_length + 1)
        user32.GetWindowTextW(window_handle, title_buffer, title_length + 1)
        if needle not in title_buffer.value.lower():
            return True

        rect = ctypes.wintypes.RECT()
        user32.GetWindowRect(window_handle, ctypes.byref(rect))
        area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
        matched_handles.append((int(window_handle), area))
        return True

    user32.EnumWindows(enum_callback_type(_on_window), 0)

    if not matched_handles:
        raise CaptureError(
            f"No visible Chrome window ({CHROME_CLASS_NAME}) matched title substring {title_substring!r}."
        )

    matched_handles.sort(key=lambda item: item[1], reverse=True)
    window_handle = matched_handles[0][0]

    if user32.IsIconic(window_handle):
        user32.ShowWindow(window_handle, SW_RESTORE)
        time.sleep(0.3)

    rect = ctypes.wintypes.RECT()
    user32.GetWindowRect(window_handle, ctypes.byref(rect))
    width = int(rect.right - rect.left)
    height = int(rect.bottom - rect.top)
    is_fullscreen = width >= screen_width and height >= screen_height

    # Avoid calling SW_MAXIMIZE when Chrome is already HTML5 fullscreen,
    # otherwise Windows restores a bordered frame.
    if maximize_if_windowed and not is_fullscreen and (
        width < screen_width - 32 or height < screen_height - 100
    ):
        user32.ShowWindow(window_handle, SW_MAXIMIZE)
        time.sleep(0.3)
        user32.GetWindowRect(window_handle, ctypes.byref(rect))
        width = int(rect.right - rect.left)
        height = int(rect.bottom - rect.top)
        is_fullscreen = width >= screen_width and height >= screen_height

    return window_handle, width, height, is_fullscreen


def _align_frame_dimensions(
    image_bgr: np.ndarray,
    output_width: int,
    output_height: int,
) -> np.ndarray:
    """Align a BGR frame to fixed even H.264 encoder dimensions."""
    frame_height, frame_width = image_bgr.shape[:2]
    if (frame_width, frame_height) == (output_width, output_height):
        return image_bgr
    if (
        frame_width <= output_width <= frame_width + 1
        and frame_height <= output_height <= frame_height + 1
    ):
        return cv2.copyMakeBorder(
            image_bgr,
            top=0,
            bottom=output_height - frame_height,
            left=0,
            right=output_width - frame_width,
            borderType=cv2.BORDER_REPLICATE,
        )
    return cv2.resize(
        image_bgr,
        (output_width, output_height),
        interpolation=cv2.INTER_AREA,
    )


def _encode_single_frame(
    container: Any,
    video_stream: Any,
    time_base: Fraction,
    image_bgr: np.ndarray,
    output_width: int,
    output_height: int,
    pts_milliseconds: int,
) -> None:
    """Encode and mux one BGR frame into an open PyAV MP4 container."""
    aligned_image = _align_frame_dimensions(image_bgr, output_width, output_height)
    video_frame = av.VideoFrame.from_ndarray(aligned_image, format="bgr24")
    video_frame.pts = pts_milliseconds
    video_frame.time_base = time_base
    for packet in video_stream.encode(video_frame):
        container.mux(packet)


def _flush_and_close_container(container: Any, video_stream: Any) -> None:
    try:
        if video_stream is not None:
            for packet in video_stream.encode():
                container.mux(packet)
    finally:
        container.close()


def _compute_thumbnail_gray(image_bgr: np.ndarray) -> np.ndarray:
    resized = cv2.resize(image_bgr, (160, 90), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)


def _save_keyframe_png(output_path: Path, image_bgr: np.ndarray) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output_path), image_bgr):
        raise RuntimeError(f"Failed to write keyframe PNG: {output_path}")


def regenerate_manifest_and_readme() -> dict[str, Any]:
    """Scan all completed test-case metadata files and rewrite manifest + README."""
    cases: list[dict[str, Any]] = []
    if TEST_CASES_DIR.is_dir():
        for metadata_path in sorted(TEST_CASES_DIR.glob("*/metadata.json")):
            if metadata_path.parent.name.startswith("_"):
                continue
            try:
                record = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(record, dict) and record.get("case_id"):
                cases.append(record)

    total_bytes = sum(
        int(case.get("mp4_bytes", 0)) + int(case.get("sample_clip_bytes", 0))
        for case in cases
    )
    total_duration_seconds = sum(float(case.get("duration_seconds", 0.0)) for case in cases)

    manifest = {
        "generated_at_iso": _iso_now(),
        "case_count": len(cases),
        "total_duration_seconds": round(total_duration_seconds, 2),
        "total_mp4_bytes": total_bytes,
        "cases": cases,
    }
    atomic_write_text(
        MANIFEST_PATH,
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
    )

    lines = [
        "# Screen-Capture Test Cases",
        "",
        f"Updated: `{manifest['generated_at_iso']}` | Cases: **{len(cases)}** | "
        f"Total duration: **{total_duration_seconds / 60.0:.1f} min** | "
        f"Total MP4 size: **{total_bytes / (1024 * 1024):.1f} MiB**",
        "",
        "| Case | Game / Subject | Category | Resolution | Duration | FPS | MP4 Size | Keyframes | Frozen Checks | Motion Delta | YouTube Source |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for case in cases:
        case_id = str(case.get("case_id", ""))
        game_name = str(case.get("game_name", ""))
        category = str(case.get("category", ""))
        resolution = f"{case.get('width', 0)}x{case.get('height', 0)}"
        duration_minutes = float(case.get("duration_seconds", 0.0)) / 60.0
        effective_fps = float(case.get("effective_fps", 0.0))
        mp4_mib = int(case.get("mp4_bytes", 0)) / (1024 * 1024)
        keyframe_count = int(case.get("keyframe_count", 0))
        frozen_intervals = int(case.get("frozen_check_intervals", 0))
        motion_delta = float(case.get("mean_motion_luma_delta", 0.0))
        youtube_title = str(case.get("youtube_title", "")).replace("|", "/")
        youtube_url = str(case.get("youtube_url", ""))
        source_cell = f"[{youtube_title}]({youtube_url})" if youtube_url else youtube_title
        lines.append(
            f"| `{case_id}` | {game_name} | `{category}` | `{resolution}` | "
            f"{duration_minutes:.1f} min | {effective_fps:.2f} | {mp4_mib:.1f} MiB | "
            f"{keyframe_count} | {frozen_intervals} | {motion_delta:.2f} | {source_cell} |"
        )
    lines.append("")
    lines.append("Each case directory contains `recording.mp4`, `sample_clip_12s.mp4`, `keyframes/keyframe_XX_YYYYs.png`, and `metadata.json`.")
    atomic_write_text(README_PATH, "\n".join(lines) + "\n")
    return manifest


async def record_single_case(job: dict[str, Any]) -> dict[str, Any]:
    """Capture one test case to ``backend/captures/test_cases/<case_id>/``."""
    case_id = str(job["case_id"]).strip()
    if not case_id or "/" in case_id or "\\" in case_id or ".." in case_id:
        raise ValueError(f"Invalid case_id: {case_id!r}")

    game_name = str(job.get("game_name") or case_id)
    game_slug = str(job.get("game_slug") or slugify_game_name(game_name))
    category = str(job.get("category") or "gameplay")
    genre = str(job.get("genre") or "")
    duration_seconds = float(job.get("duration_seconds", 600.0))
    if duration_seconds <= 0:
        raise ValueError("duration_seconds must be positive.")

    window_title = str(job.get("window_title") or DEFAULT_WINDOW_TITLE)
    maximize_if_windowed = bool(job.get("maximize_if_windowed", True))
    capture_fps = float(job.get("capture_fps", DEFAULT_CAPTURE_FPS))
    frame_max_side = int(job.get("frame_max_side", DEFAULT_FRAME_MAX_SIDE))
    keyframe_interval_seconds = float(
        job.get("keyframe_interval_seconds", DEFAULT_KEYFRAME_INTERVAL_SECONDS)
    )
    sample_clip_seconds = float(
        job.get("sample_clip_seconds", DEFAULT_SAMPLE_CLIP_SECONDS)
    )
    job_id = str(job.get("job_id") or case_id)

    _check_free_disk_space(TEST_CASES_DIR)

    output_directory = TEST_CASES_DIR / case_id
    keyframes_directory = output_directory / "keyframes"
    output_directory.mkdir(parents=True, exist_ok=True)
    keyframes_directory.mkdir(parents=True, exist_ok=True)

    partial_mp4_path = output_directory / "recording.mp4.part"
    final_mp4_path = output_directory / "recording.mp4"
    sample_clip_path = output_directory / "sample_clip_12s.mp4"
    metadata_path = output_directory / "metadata.json"

    if partial_mp4_path.exists():
        partial_mp4_path.unlink()

    window_handle, window_width, window_height, window_is_fullscreen = (
        find_youtube_chrome_window(
            window_title, maximize_if_windowed=maximize_if_windowed
        )
    )

    config = CaptureConfig(
        window_hwnd=window_handle,
        capture_fps=capture_fps,
        frame_max_side=frame_max_side,
        video_fps=DEFAULT_VIDEO_FPS,
        video_seconds=DEFAULT_VIDEO_SECONDS,
        video_max_side=DEFAULT_VIDEO_MAX_SIDE,
        jpeg_quality=DEFAULT_JPEG_QUALITY,
    )

    capture_session = ProcessCapture(config)
    recorded_at_iso = _iso_now()
    _write_status(
        {
            "state": "starting",
            "job_id": job_id,
            "case_id": case_id,
            "game_name": game_name,
            "window_size": f"{window_width}x{window_height}",
            "window_is_fullscreen": window_is_fullscreen,
            "duration_target_seconds": duration_seconds,
            "elapsed_seconds": 0.0,
            "frames_written": 0,
        }
    )

    await capture_session.start(startup_timeout_seconds=10.0)

    container: Any = None
    video_stream: Any = None
    time_base = Fraction(1, 1000)
    output_width = 0
    output_height = 0
    frames_written = 0
    keyframe_count = 0
    last_sequence = -1
    first_captured_at: float | None = None
    previous_pts_milliseconds: int | None = None
    next_keyframe_elapsed = 0.0
    next_motion_check_elapsed = DEFAULT_MOTION_CHECK_INTERVAL_SECONDS
    next_status_elapsed = DEFAULT_STATUS_INTERVAL_SECONDS
    previous_thumbnail: np.ndarray | None = None
    motion_deltas: list[float] = []
    frozen_check_intervals = 0
    sample_clip_bytes = 0
    worker_stats: dict[str, Any] = {}
    recording_started_at = time.monotonic()
    last_status_written = False

    try:
        while True:
            elapsed_seconds = time.monotonic() - recording_started_at
            frame = capture_session.latest_frame()

            if frame is not None and frame.sequence > last_sequence:
                last_sequence = frame.sequence

                if container is None:
                    output_width = _even_dimension(frame.width)
                    output_height = _even_dimension(frame.height)
                    stream_rate = max(1, min(60, round(capture_fps)))
                    container = av.open(str(partial_mp4_path), mode="w", format="mp4")
                    video_stream = container.add_stream(
                        "libx264",
                        rate=stream_rate,
                        options={
                            "preset": "veryfast",
                            "crf": "22",
                            "threads": "4",
                        },
                    )
                    video_stream.codec_context.width = output_width
                    video_stream.codec_context.height = output_height
                    video_stream.codec_context.pix_fmt = "yuv420p"
                    video_stream.codec_context.time_base = time_base
                    video_stream.time_base = time_base
                    first_captured_at = frame.captured_at

                assert first_captured_at is not None
                raw_pts = round((frame.captured_at - first_captured_at) * 1000.0)
                pts_milliseconds = (
                    raw_pts
                    if previous_pts_milliseconds is None
                    else max(previous_pts_milliseconds + 1, raw_pts)
                )
                previous_pts_milliseconds = pts_milliseconds

                await asyncio.to_thread(
                    _encode_single_frame,
                    container,
                    video_stream,
                    time_base,
                    frame.image_bgr,
                    output_width,
                    output_height,
                    pts_milliseconds,
                )
                frames_written += 1

                if elapsed_seconds >= next_keyframe_elapsed:
                    keyframe_path = (
                        keyframes_directory
                        / f"keyframe_{keyframe_count:02d}_{int(elapsed_seconds):04d}s.png"
                    )
                    await asyncio.to_thread(
                        _save_keyframe_png, keyframe_path, frame.image_bgr
                    )
                    keyframe_count += 1
                    next_keyframe_elapsed = (
                        elapsed_seconds + keyframe_interval_seconds
                    )
                    if not last_status_written:
                        _write_status(
                            {
                                "state": "recording",
                                "job_id": job_id,
                                "case_id": case_id,
                                "game_name": game_name,
                                "width": output_width,
                                "height": output_height,
                                "window_is_fullscreen": window_is_fullscreen,
                                "duration_target_seconds": duration_seconds,
                                "elapsed_seconds": round(elapsed_seconds, 2),
                                "frames_written": frames_written,
                                "keyframe_count": keyframe_count,
                                "first_keyframe_path": str(keyframe_path),
                            }
                        )
                        last_status_written = True

                if elapsed_seconds >= next_motion_check_elapsed:
                    current_thumbnail = _compute_thumbnail_gray(frame.image_bgr)
                    if previous_thumbnail is not None:
                        delta = float(
                            np.mean(
                                np.abs(
                                    current_thumbnail.astype(np.int16)
                                    - previous_thumbnail.astype(np.int16)
                                )
                            )
                        )
                        motion_deltas.append(delta)
                        if delta < FROZEN_LUMA_DELTA_THRESHOLD:
                            frozen_check_intervals += 1
                    previous_thumbnail = current_thumbnail
                    next_motion_check_elapsed = (
                        elapsed_seconds + DEFAULT_MOTION_CHECK_INTERVAL_SECONDS
                    )

            if elapsed_seconds >= next_status_elapsed:
                _write_status(
                    {
                        "state": "recording",
                        "job_id": job_id,
                        "case_id": case_id,
                        "game_name": game_name,
                        "width": output_width,
                        "height": output_height,
                        "window_is_fullscreen": window_is_fullscreen,
                        "duration_target_seconds": duration_seconds,
                        "elapsed_seconds": round(elapsed_seconds, 2),
                        "frames_written": frames_written,
                        "keyframe_count": keyframe_count,
                        "frozen_check_intervals": frozen_check_intervals,
                        "last_motion_luma_delta": (
                            round(motion_deltas[-1], 3) if motion_deltas else 0.0
                        ),
                    }
                )
                next_status_elapsed = elapsed_seconds + DEFAULT_STATUS_INTERVAL_SECONDS

            if capture_session.window_closed:
                break
            if elapsed_seconds >= duration_seconds:
                break

            await asyncio.sleep(DEFAULT_POLL_INTERVAL_SECONDS)

        try:
            clip = await capture_session.recent_mp4(sample_clip_seconds)
            sample_clip_path.write_bytes(clip.mp4_bytes)
            sample_clip_bytes = len(clip.mp4_bytes)
        except CaptureError:
            sample_clip_bytes = 0

        try:
            worker_stats = await capture_session.stats()
        except CaptureError:
            worker_stats = {}
    finally:
        if container is not None:
            await asyncio.to_thread(_flush_and_close_container, container, video_stream)
            if frames_written >= 1 and partial_mp4_path.exists():
                os.replace(partial_mp4_path, final_mp4_path)
            elif partial_mp4_path.exists():
                partial_mp4_path.unlink(missing_ok=True)
        await capture_session.stop()

    actual_duration_seconds = time.monotonic() - recording_started_at
    if previous_pts_milliseconds is not None and previous_pts_milliseconds > 0:
        actual_duration_seconds = max(
            actual_duration_seconds, previous_pts_milliseconds / 1000.0
        )
    effective_fps = (
        frames_written / actual_duration_seconds if actual_duration_seconds > 0 else 0.0
    )
    mp4_bytes = final_mp4_path.stat().st_size if final_mp4_path.exists() else 0
    mean_motion_delta = (
        sum(motion_deltas) / len(motion_deltas) if motion_deltas else 0.0
    )

    metadata: dict[str, Any] = {
        "case_id": case_id,
        "job_id": job_id,
        "game_slug": game_slug,
        "game_name": game_name,
        "category": category,
        "genre": genre,
        "youtube_url": str(job.get("youtube_url") or ""),
        "youtube_title": str(job.get("youtube_title") or ""),
        "youtube_channel": str(job.get("youtube_channel") or ""),
        "youtube_start_offset_seconds": int(job.get("youtube_start_offset_seconds", 0)),
        "youtube_playback_quality": str(job.get("youtube_playback_quality") or ""),
        "recorded_at_iso": recorded_at_iso,
        "duration_seconds": round(actual_duration_seconds, 2),
        "frames_written": frames_written,
        "effective_fps": round(effective_fps, 3),
        "width": output_width,
        "height": output_height,
        "window_is_fullscreen": window_is_fullscreen,
        "mp4_bytes": mp4_bytes,
        "sample_clip_bytes": sample_clip_bytes,
        "keyframe_count": keyframe_count,
        "mean_motion_luma_delta": round(mean_motion_delta, 3),
        "frozen_check_intervals": frozen_check_intervals,
        "worker_stats": worker_stats,
    }
    atomic_write_text(
        metadata_path,
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
    )
    regenerate_manifest_and_readme()

    _write_status(
        {
            "state": "completed",
            "job_id": job_id,
            "case_id": case_id,
            "game_name": game_name,
            "width": output_width,
            "height": output_height,
            "duration_seconds": round(actual_duration_seconds, 2),
            "frames_written": frames_written,
            "effective_fps": round(effective_fps, 3),
            "mp4_bytes": mp4_bytes,
            "sample_clip_bytes": sample_clip_bytes,
            "keyframe_count": keyframe_count,
            "mean_motion_luma_delta": round(mean_motion_delta, 3),
            "frozen_check_intervals": frozen_check_intervals,
            "metadata_path": str(metadata_path),
        }
    )
    return metadata


async def run_daemon(idle_timeout_seconds: float) -> None:
    """Poll ``_control/command.json`` and execute jobs sequentially."""
    CONTROL_DIR.mkdir(parents=True, exist_ok=True)
    last_job_id: str | None = None
    last_activity_at = time.monotonic()

    _set_keep_awake(True)
    try:
        _write_status(
            {
                "state": "idle",
                "job_id": None,
                "case_id": None,
                "pid": os.getpid(),
                "message": "Capture daemon ready.",
            }
        )
        print(f"Capture daemon started (pid={os.getpid()}). Watching {COMMAND_PATH}", flush=True)

        while True:
            if COMMAND_PATH.is_file():
                try:
                    raw_text = COMMAND_PATH.read_text(encoding="utf-8")
                    job = json.loads(raw_text)
                except (OSError, json.JSONDecodeError):
                    job = None

                if isinstance(job, dict):
                    job_id = str(job.get("job_id") or "").strip()
                    action = str(job.get("action") or "record").strip()

                    if job_id and job_id != last_job_id:
                        last_job_id = job_id
                        last_activity_at = time.monotonic()

                        if action == "shutdown":
                            _write_status(
                                {
                                    "state": "stopped",
                                    "job_id": job_id,
                                    "pid": os.getpid(),
                                    "message": "Daemon stopped by shutdown command.",
                                }
                            )
                            print("Capture daemon received shutdown command.", flush=True)
                            return

                        if action == "record":
                            try:
                                print(
                                    f"Starting job {job_id}: case={job.get('case_id')} "
                                    f"duration={job.get('duration_seconds')}s",
                                    flush=True,
                                )
                                metadata = await record_single_case(job)
                                print(
                                    f"Completed job {job_id}: {metadata['width']}x{metadata['height']} "
                                    f"{metadata['frames_written']}f {metadata['mp4_bytes'] / (1024 * 1024):.1f} MiB",
                                    flush=True,
                                )
                            except Exception as error:
                                error_text = f"{type(error).__name__}: {error}"
                                print(f"Job {job_id} failed: {error_text}", file=sys.stderr, flush=True)
                                _write_status(
                                    {
                                        "state": "failed",
                                        "job_id": job_id,
                                        "case_id": job.get("case_id"),
                                        "error": error_text,
                                    }
                                )
                            last_activity_at = time.monotonic()
                        else:
                            _write_status(
                                {
                                    "state": "failed",
                                    "job_id": job_id,
                                    "error": f"Unknown action: {action!r}",
                                }
                            )

            if time.monotonic() - last_activity_at >= idle_timeout_seconds:
                _write_status(
                    {
                        "state": "stopped",
                        "job_id": last_job_id,
                        "pid": os.getpid(),
                        "message": f"Daemon exited after {idle_timeout_seconds:.0f}s idle timeout.",
                    }
                )
                return

            await asyncio.sleep(DEFAULT_DAEMON_POLL_SECONDS)
    finally:
        _set_keep_awake(False)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.record_test_cases",
        description="Record high-resolution screen-capture test cases from a YouTube Chrome window.",
    )
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--daemon",
        action="store_true",
        help="Run a background daemon controlled via _control/command.json.",
    )
    mode_group.add_argument(
        "--one",
        action="store_true",
        help="Record a single test case directly from CLI arguments.",
    )
    parser.add_argument("--idle-timeout-seconds", type=float, default=DEFAULT_DAEMON_IDLE_TIMEOUT_SECONDS)
    parser.add_argument("--case-id", type=str, default="")
    parser.add_argument("--game-name", type=str, default="")
    parser.add_argument("--game-slug", type=str, default="")
    parser.add_argument("--category", type=str, default="gameplay")
    parser.add_argument("--genre", type=str, default="")
    parser.add_argument("--duration-seconds", type=float, default=600.0)
    parser.add_argument("--window-title", type=str, default=DEFAULT_WINDOW_TITLE)
    parser.add_argument("--capture-fps", type=float, default=DEFAULT_CAPTURE_FPS)
    parser.add_argument("--frame-max-side", type=int, default=DEFAULT_FRAME_MAX_SIDE)
    parser.add_argument("--youtube-url", type=str, default="")
    parser.add_argument("--youtube-title", type=str, default="")
    parser.add_argument("--youtube-channel", type=str, default="")
    parser.add_argument("--youtube-start-offset-seconds", type=int, default=0)
    parser.add_argument("--youtube-playback-quality", type=str, default="")
    return parser


def main(argv: list[str] | None = None) -> None:
    _enable_dpi_awareness()
    arguments = _build_parser().parse_args(argv)

    if arguments.daemon:
        try:
            asyncio.run(run_daemon(arguments.idle_timeout_seconds))
        except KeyboardInterrupt:
            _write_status({"state": "stopped", "message": "Daemon interrupted."})
        return

    if not arguments.case_id:
        print("--case-id is required with --one.", file=sys.stderr)
        raise SystemExit(1)

    job = {
        "job_id": arguments.case_id,
        "case_id": arguments.case_id,
        "game_name": arguments.game_name or arguments.case_id,
        "game_slug": arguments.game_slug,
        "category": arguments.category,
        "genre": arguments.genre,
        "duration_seconds": arguments.duration_seconds,
        "window_title": arguments.window_title,
        "capture_fps": arguments.capture_fps,
        "frame_max_side": arguments.frame_max_side,
        "youtube_url": arguments.youtube_url,
        "youtube_title": arguments.youtube_title,
        "youtube_channel": arguments.youtube_channel,
        "youtube_start_offset_seconds": arguments.youtube_start_offset_seconds,
        "youtube_playback_quality": arguments.youtube_playback_quality,
    }
    _set_keep_awake(True)
    try:
        asyncio.run(record_single_case(job))
    finally:
        _set_keep_awake(False)


if __name__ == "__main__":
    main()
