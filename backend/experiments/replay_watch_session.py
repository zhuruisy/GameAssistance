"""Step 9d: Replay recorded gameplay videos through the real WatchSession for cost & latency accounting.

Drives the production ``WatchSession`` (L0 ``FrameMotionGate``, ``Decision 2``,
L1 4-route cascade gating & per-tier cooldowns, ``dual_frame`` / ``mp4``
escalation, 4-tier ``GeminiEngine`` replies, and slimmed ``utility`` notes)
over recorded ``backend/captures/test_cases/*/recording.mp4`` clips using a
virtual monotonic clock so multi-minute gameplay slices complete in ~1–2
minutes while preserving realistic serial-loop timing, cooldowns, and rolling
buffers.

Outputs:
- ``backend/captures/replay-cost-<timestamp>.md`` (human-readable report)
- ``backend/captures/replay-cost-<timestamp>.json`` (structured telemetry)

Usage::

    uv --directory backend run python -m experiments.replay_watch_session --dry-run
    uv --directory backend run python -m experiments.replay_watch_session
    uv --directory backend run python -m experiments.replay_watch_session --cases 01_dota-2 --duration 180
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import statistics
import sys
import tempfile
import time
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import av
import cv2
import numpy as np

from app.capture import CAPTURES_DIR
from app.capture.base import CapturedFrame, CaptureError, ClipResult, EncodedFrame
from app.capture.buffers import VideoRingBuffer
from app.config import Settings, load_settings
from app.encode import DEFAULT_MAX_SIDE, DEFAULT_QUALITY, encode_jpeg
from app.engines.base import (
    Engine,
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
)
from app.engines.gemini import GeminiEngine
from app.session import (
    DecisionEvent,
    ModelRoute,
    ReplyCompletedEvent,
    SessionConfig,
    SessionErrorEvent,
    SessionStatusEvent,
    StateUpdatedEvent,
    TickSkippedEvent,
    VideoEscalationMode,
    WatchSession,
)
from app.state import PacingMode, load_game_profile, resolve_pacing_mode
from app.tts.chunker import sanitize_text_for_speech
from experiments.bench_fast_companion import (
    MARKDOWN_PATTERN,
    MICRO_COACHING_PATTERN,
    extract_clean_gameplay_bgr,
    redact_secrets,
)

TEST_CASES_DIR = CAPTURES_DIR / "test_cases"

# Google AI Studio paid-tier pricing per 1M tokens (input_usd, output_usd).
# Longer prefixes appear before shorter ones so substring prefix matching is exact.
MODEL_PRICING_PREFIXES: tuple[tuple[str, tuple[float, float]], ...] = (
    ("gemini-decision-2", (0.10, 0.00)),
    ("gemini-decision-1", (0.10, 0.00)),
    ("gemini-4-neon", (3.00, 15.00)),
    ("gemini-neon", (3.00, 15.00)),
    ("gemini-4-helium", (1.50, 7.50)),
    ("gemini-helium", (1.50, 7.50)),
    ("gemini-4-hydrogen", (1.50, 7.50)),
    ("gemini-hydrogen", (1.50, 7.50)),
    ("gemini-3.8-flash", (0.825, 4.125)),
    ("gemini-3.6-flash", (0.75, 3.75)),
    ("gemini-3.5-flash-lite", (0.30, 2.50)),
    ("gemini-3.5-flash", (1.50, 9.00)),
    ("gemini-3.1-flash-lite", (0.25, 1.50)),
    ("gemma-4-26b-a4b-it", (0.075, 0.225)),
    ("gemma-4-31b-it", (0.20, 0.40)),
)

# OpenRouter Seed-TTS 3.0 billing verified against live 2026-12-21 statement:
# list price $20/1M chars, real Chinese billing ~1.85x ($37/1M spoken chars).
SEED_TTS_LIST_USD_PER_MILLION_CHARS = 20.0
SEED_TTS_REAL_CHINESE_MULTIPLIER = 1.85

# Task 008 60.6-minute Dota 2 live baseline anchor (2026-12-21-dota2-mvp-feedback.md).
TASK_008_HOURLY_BASELINE_USD = 4.66
TASK_008_BREAKDOWN_USD: dict[str, float] = {
    "decision": 0.062,
    "fast": 0.035,
    "medium": 0.000,
    "strong": 1.843,
    "notes": 2.641,
    "tts": 0.149,
}


@dataclass(frozen=True)
class ReplayCaseSpec:
    """Definition of one recorded video slice to replay through ``WatchSession``."""

    case_id: str
    game_name: str
    pacing_preference: str
    start_offset_seconds: float
    duration_seconds: float
    expect_zero_replies: bool = False
    crop_browser_chrome: bool = True


DEFAULT_REPLAY_CASES: tuple[ReplayCaseSpec, ...] = (
    ReplayCaseSpec(
        case_id="01_dota-2",
        game_name="Dota 2",
        pacing_preference="auto",
        start_offset_seconds=120.0,
        duration_seconds=300.0,
    ),
    ReplayCaseSpec(
        case_id="02_counter-strike-2",
        game_name="Counter-Strike 2",
        pacing_preference="auto",
        start_offset_seconds=120.0,
        duration_seconds=180.0,
    ),
    ReplayCaseSpec(
        case_id="03_the-bazaar",
        game_name="The Bazaar",
        pacing_preference="auto",
        start_offset_seconds=120.0,
        duration_seconds=180.0,
    ),
    ReplayCaseSpec(
        case_id="06_non-game-cute-dogs",
        game_name="Cute Dogs",
        pacing_preference="balanced",
        start_offset_seconds=60.0,
        duration_seconds=90.0,
        expect_zero_replies=True,
    ),
)


def _configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def pricing_for_model(model_name: str) -> tuple[float, float]:
    """Return ``(input_usd_per_1m, output_usd_per_1m)`` for ``model_name``."""
    lowered = model_name.strip().lower()
    for prefix, rates in MODEL_PRICING_PREFIXES:
        if lowered.startswith(prefix):
            return rates
    return (0.0, 0.0)


def compute_token_cost_usd(
    model_name: str,
    *,
    input_tokens: int,
    output_tokens: int,
) -> float:
    """Compute uncached upper-bound USD token cost for one model call."""
    input_rate, output_rate = pricing_for_model(model_name)
    return (
        (input_tokens * input_rate) + (output_tokens * output_rate)
    ) / 1_000_000.0


def compute_tts_cost_usd(
    spoken_char_count: int, *, multiplier: float = SEED_TTS_REAL_CHINESE_MULTIPLIER
) -> float:
    """Estimate Seed-TTS 3.0 OpenRouter USD cost for ``spoken_char_count`` chars."""
    return (
        spoken_char_count * SEED_TTS_LIST_USD_PER_MILLION_CHARS * multiplier
    ) / 1_000_000.0


class VirtualClock:
    """Monotonic clock advancing smoothly in real time plus explicit virtual jumps.

    During an active tick, real API latency elapses naturally on ``now()``.
    Between ticks, ``RecordedVideoCapture`` advances the offset by
    ``virtual_interval_seconds`` (default ``5.0``), reproducing the exact
    serial-loop cadence of a real game session without waiting real minutes.
    """

    def __init__(self, *, initial_monotonic: float = 10_000.0) -> None:
        self._started_real_monotonic = time.monotonic()
        self._initial_virtual_monotonic = float(initial_monotonic)
        self._virtual_offset_seconds = float(initial_monotonic)

    def now(self) -> float:
        """Current virtual monotonic timestamp in seconds."""
        return self._virtual_offset_seconds + (
            time.monotonic() - self._started_real_monotonic
        )

    def elapsed_seconds(self) -> float:
        """Total virtual seconds elapsed since this clock was constructed."""
        return max(0.0, self.now() - self._initial_virtual_monotonic)

    def advance(self, delta_seconds: float) -> None:
        """Jump virtual time forward by ``delta_seconds``."""
        if delta_seconds > 0.0:
            self._virtual_offset_seconds += delta_seconds

    def ensure_at_least(self, target_monotonic: float) -> None:
        """Ensure ``now()`` is never behind ``target_monotonic``."""
        current = self.now()
        if target_monotonic > current:
            self._virtual_offset_seconds += target_monotonic - current


def _scale_bgr_frame(image_bgr: np.ndarray, *, max_side: int) -> np.ndarray:
    """Resize ``image_bgr`` so its longer side is at most ``max_side`` pixels."""
    height, width = image_bgr.shape[:2]
    longer_side = max(height, width)
    if longer_side <= max_side:
        return image_bgr
    scale = max_side / float(longer_side)
    resized_width = max(2, int(round(width * scale)))
    resized_height = max(2, int(round(height * scale)))
    return cv2.resize(
        image_bgr,
        (resized_width, resized_height),
        interpolation=cv2.INTER_AREA,
    )


class RecordedVideoCapture:
    """PyAV-backed ``CaptureSource`` replaying a recorded MP4 slice on a ``VirtualClock``.

    Maintains a genuine ``VideoRingBuffer`` populated at ``video_buffer_fps``
    (default ``2.0`` FPS) so ``recent_frames()`` (``dual_frame`` escalation)
    and ``recent_mp4()`` (``mp4`` escalation) execute the exact same code paths
    as live Windows Graphics Capture.
    """

    def __init__(
        self,
        video_path: Path,
        *,
        virtual_clock: VirtualClock,
        start_offset_seconds: float,
        duration_seconds: float,
        virtual_interval_seconds: float = 5.0,
        video_buffer_seconds: float = 15.0,
        video_buffer_fps: float = 2.0,
        frame_max_side: int = DEFAULT_MAX_SIDE,
        jpeg_quality: int = DEFAULT_QUALITY,
        crop_browser_chrome: bool = True,
    ) -> None:
        self._video_path = video_path
        self._virtual_clock = virtual_clock
        self._start_offset_seconds = float(start_offset_seconds)
        self._end_offset_seconds = float(start_offset_seconds + duration_seconds)
        self._virtual_interval_seconds = float(virtual_interval_seconds)
        self._video_buffer_seconds = float(video_buffer_seconds)
        self._video_buffer_step_seconds = 1.0 / float(video_buffer_fps)
        self._frame_max_side = frame_max_side
        self._jpeg_quality = jpeg_quality
        self._crop_browser_chrome = crop_browser_chrome

        self._container: av.container.InputContainer | None = None
        self._video_stream: av.video.stream.VideoStream | None = None
        self._frame_iterator: Iterator[av.VideoFrame] | None = None
        self._video_buffer = VideoRingBuffer(
            max_seconds=video_buffer_seconds,
            max_frames=max(8, int(round(video_buffer_seconds * video_buffer_fps)) + 4),
        )
        self._base_virtual_monotonic: float = 0.0
        self._is_alive = False
        self._window_closed = False
        self._has_delivered_first_frame = False
        self._sequence = 0
        self._last_ring_pts_seconds: float | None = None
        self._last_ring_captured_at: float | None = None
        self._last_delivered_pts_seconds: float | None = None
        self._first_delivered_pts_seconds: float | None = None

    @property
    def is_alive(self) -> bool:
        return self._is_alive

    @property
    def window_closed(self) -> bool:
        return self._window_closed

    @property
    def simulated_video_span_seconds(self) -> float:
        """Actual video timeline span covered from first tick to last tick."""
        if (
            self._first_delivered_pts_seconds is None
            or self._last_delivered_pts_seconds is None
        ):
            return 0.0
        return max(
            0.0,
            (self._last_delivered_pts_seconds - self._first_delivered_pts_seconds)
            + self._virtual_interval_seconds,
        )

    def _to_virtual_monotonic(self, video_pts_seconds: float) -> float:
        return self._base_virtual_monotonic + (
            video_pts_seconds - self._start_offset_seconds
        )

    def _frame_pts_seconds(self, video_frame: av.VideoFrame) -> float:
        if video_frame.time is not None:
            return float(video_frame.time)
        if video_frame.pts is not None and self._video_stream is not None:
            if self._video_stream.time_base is not None:
                return float(video_frame.pts * self._video_stream.time_base)
        return 0.0

    def _convert_and_clean(self, video_frame: av.VideoFrame) -> np.ndarray:
        raw_bgr = video_frame.to_ndarray(format="bgr24")
        cleaned_bgr = extract_clean_gameplay_bgr(
            raw_bgr, crop_browser_chrome=self._crop_browser_chrome
        )
        return _scale_bgr_frame(cleaned_bgr, max_side=self._frame_max_side)

    def _push_to_ring_buffer(
        self, scaled_bgr: np.ndarray, *, video_pts_seconds: float
    ) -> None:
        captured_at = self._to_virtual_monotonic(video_pts_seconds)
        if (
            self._last_ring_captured_at is not None
            and captured_at <= self._last_ring_captured_at
        ):
            return
        jpeg_bytes = encode_jpeg(
            scaled_bgr,
            max_side=self._frame_max_side,
            quality=self._jpeg_quality,
        )
        height, width = int(scaled_bgr.shape[0]), int(scaled_bgr.shape[1])
        self._video_buffer.append(
            EncodedFrame(
                jpeg_bytes=jpeg_bytes,
                width=width,
                height=height,
                captured_at=captured_at,
                wgc_timespan=int(max(0.0, video_pts_seconds) * 10_000_000),
            )
        )
        self._last_ring_pts_seconds = video_pts_seconds
        self._last_ring_captured_at = captured_at

    def _decode_until(
        self, target_video_seconds: float
    ) -> tuple[np.ndarray, float] | None:
        if self._frame_iterator is None:
            return None

        ring_window_start = target_video_seconds - self._video_buffer_seconds
        for video_frame in self._frame_iterator:
            pts_seconds = self._frame_pts_seconds(video_frame)
            if pts_seconds < ring_window_start:
                continue

            if pts_seconds < target_video_seconds:
                if (
                    self._last_ring_pts_seconds is None
                    or (pts_seconds - self._last_ring_pts_seconds)
                    >= self._video_buffer_step_seconds
                ):
                    scaled_bgr = self._convert_and_clean(video_frame)
                    self._push_to_ring_buffer(
                        scaled_bgr, video_pts_seconds=pts_seconds
                    )
                continue

            scaled_bgr = self._convert_and_clean(video_frame)
            self._push_to_ring_buffer(scaled_bgr, video_pts_seconds=pts_seconds)
            return scaled_bgr, pts_seconds

        self._window_closed = True
        self._is_alive = False
        return None

    async def start(self) -> None:
        if not self._video_path.is_file():
            raise CaptureError(f"Recorded video not found: {self._video_path}")
        container = av.open(str(self._video_path))
        if not container.streams.video:
            container.close()
            raise CaptureError(f"No video stream in {self._video_path}")

        video_stream = container.streams.video[0]
        video_stream.codec_context.thread_type = "AUTO"
        seek_target_seconds = max(
            0.0, self._start_offset_seconds - self._video_buffer_seconds - 1.0
        )
        if seek_target_seconds > 0.0:
            container.seek(
                int(seek_target_seconds * av.time_base),
                any_frame=False,
                backward=True,
            )

        self._container = container
        self._video_stream = video_stream
        self._frame_iterator = container.decode(video_stream)
        self._base_virtual_monotonic = self._virtual_clock.now()
        self._is_alive = True
        self._window_closed = False

    async def stop(self) -> None:
        self._is_alive = False
        if self._container is not None:
            try:
                self._container.close()
            finally:
                self._container = None
                self._video_stream = None
                self._frame_iterator = None

    def latest_frame(self) -> CapturedFrame | None:
        if not self._is_alive or self._window_closed:
            return None

        if self._has_delivered_first_frame:
            self._virtual_clock.advance(self._virtual_interval_seconds)

        target_video_seconds = self._start_offset_seconds + max(
            0.0, self._virtual_clock.now() - self._base_virtual_monotonic
        )
        if target_video_seconds > self._end_offset_seconds:
            self._window_closed = True
            self._is_alive = False
            return None

        decoded = self._decode_until(target_video_seconds)
        if decoded is None:
            return None

        scaled_bgr, actual_pts_seconds = decoded
        virtual_timestamp = self._to_virtual_monotonic(actual_pts_seconds)
        self._virtual_clock.ensure_at_least(virtual_timestamp)
        self._has_delivered_first_frame = True
        self._sequence += 1
        if self._first_delivered_pts_seconds is None:
            self._first_delivered_pts_seconds = actual_pts_seconds
        self._last_delivered_pts_seconds = actual_pts_seconds

        height, width = int(scaled_bgr.shape[0]), int(scaled_bgr.shape[1])
        return CapturedFrame(
            image_bgr=scaled_bgr,
            width=width,
            height=height,
            sequence=self._sequence,
            captured_at=virtual_timestamp,
            wgc_timespan=int(max(0.0, actual_pts_seconds) * 10_000_000),
        )

    async def recent_frames(self, seconds: float) -> list[EncodedFrame]:
        return self._video_buffer.slice_seconds(seconds)

    async def recent_mp4(self, seconds: float) -> ClipResult:
        return await asyncio.to_thread(self._video_buffer.export_mp4, seconds)


class _DryRunNoOpEngine:
    """Zero-API engine for ``--dry-run`` offline video decoding & L0 motion-gate checks."""

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        del request
        yield TextDelta(text="")
        yield ReplyDone(
            result=ReplyResult(
                text="",
                model="dry-run",
                ttft_s=0.0,
                total_s=0.0,
                input_tokens=0,
                output_tokens=0,
            )
        )

    async def aclose(self) -> None:
        return None


@dataclass
class ReplyRecord:
    """Recorded metrics and spoken text for one completed reply."""

    video_offset_seconds: float
    frame_sequence: int
    route: str
    tier: str
    model: str
    ttft_seconds: float | None
    total_seconds: float
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cached_tokens: int
    image_tokens: int
    char_count: int
    tts_char_count: int
    cost_usd: float
    tts_cost_usd: float
    has_markdown: bool
    has_micro_flag: bool
    text: str


@dataclass
class CaseReplayReport:
    """Aggregated telemetry, route distribution, and extrapolated hourly cost for one case."""

    case_id: str
    game_name: str
    pacing_mode: str
    video_escalation_mode: str
    start_offset_seconds: float
    requested_duration_seconds: float
    simulated_duration_seconds: float
    wall_duration_seconds: float
    total_ticks_evaluated: int
    ticks_completed: int
    ticks_skipped: int
    motion_ticks_skipped: int
    decisions_made: int
    gameplay_active_ticks: int
    notable_event_ticks: int
    needs_video_ticks: int
    video_escalations: int
    routes_downgraded: int
    raw_route_counts: dict[str, int]
    effective_route_counts: dict[str, int]
    route_reason_counts: dict[str, int]
    replies_completed: int
    state_updates_completed: int
    errors_count: int
    decision_input_tokens: int
    decision_latency_median_seconds: float | None
    decision_cost_usd: float
    reply_cost_by_route_usd: dict[str, float]
    notes_input_tokens: int
    notes_output_tokens: int
    notes_cost_usd: float
    notes_final_chars: int
    notes_final_markdown: str
    tts_spoken_chars: int
    tts_list_cost_usd: float
    tts_real_cost_usd: float
    total_slice_cost_usd: float
    hourly_scale_factor: float
    projected_hourly_total_usd: float
    projected_hourly_breakdown_usd: dict[str, float]
    fast_ttft_median_seconds: float | None
    fast_ttft_p95_seconds: float | None
    medium_ttft_median_seconds: float | None
    strong_ttft_median_seconds: float | None
    all_ttft_median_seconds: float | None
    avg_reply_chars: float
    markdown_leak_count: int
    micro_flag_count: int
    expect_zero_replies: bool
    errors: list[str] = field(default_factory=list)
    replies: list[ReplyRecord] = field(default_factory=list)


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * percentile
    lower_index = int(rank)
    upper_index = min(len(ordered) - 1, lower_index + 1)
    fraction = rank - lower_index
    return ordered[lower_index] * (1.0 - fraction) + ordered[upper_index] * fraction


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    return float(statistics.median(values))


async def replay_one_case(
    case: ReplayCaseSpec,
    *,
    settings: Settings,
    model_engine: Engine,
    virtual_interval_seconds: float,
    video_escalation_mode: VideoEscalationMode,
    enable_motion_gate: bool,
    dry_run: bool,
) -> CaseReplayReport:
    """Replay one recorded MP4 case through the real ``WatchSession``."""
    video_path = TEST_CASES_DIR / case.case_id / "recording.mp4"
    virtual_clock = VirtualClock()
    capture_source = RecordedVideoCapture(
        video_path,
        virtual_clock=virtual_clock,
        start_offset_seconds=case.start_offset_seconds,
        duration_seconds=case.duration_seconds,
        virtual_interval_seconds=virtual_interval_seconds,
        crop_browser_chrome=case.crop_browser_chrome,
    )

    profile = load_game_profile(case.game_name)
    pacing_mode = resolve_pacing_mode(case.pacing_preference, profile)
    decision_model_name = settings.gemini_decision_model
    utility_model_name = settings.gemini_utility_model or settings.gemini_model

    raw_route_counter: Counter[str] = Counter()
    effective_route_counter: Counter[str] = Counter()
    route_reason_counter: Counter[str] = Counter()
    decision_latencies: list[float] = []
    decision_input_tokens = 0
    gameplay_active_ticks = 0
    notable_event_ticks = 0
    needs_video_ticks = 0

    notes_input_tokens = 0
    notes_output_tokens = 0
    notes_final_markdown = ""

    replies: list[ReplyRecord] = []
    reply_cost_by_route: dict[str, float] = {
        ModelRoute.FAST_COMPANION.value: 0.0,
        ModelRoute.TACTICAL_ADVICE.value: 0.0,
        ModelRoute.STRONG_ADVICE.value: 0.0,
    }
    errors: list[str] = []
    consecutive_errors = 0
    aborted_reason: str | None = None

    wall_started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix=f"replay-{case.case_id}-") as temp_dir:
        session_config = SessionConfig.for_pacing(
            pacing_mode,
            game_name=case.game_name,
            games_directory=Path(temp_dir),
            interval_seconds=0.001,
            enable_motion_gate=enable_motion_gate,
            enable_decision=not dry_run,
            enable_reply=not dry_run,
            enable_state_updates=not dry_run,
            video_escalation_mode=video_escalation_mode,
        )
        session = WatchSession(
            capture_source,
            model_engine,
            session_config,
            owns_capture=True,
            owns_engine=False,
            monotonic_clock=virtual_clock.now,
        )

        print(
            f"\n[{case.case_id}] Replaying {case.game_name} "
            f"(pacing={pacing_mode.value}, video={video_escalation_mode.value}, "
            f"slice={case.start_offset_seconds:.0f}s..{case.start_offset_seconds + case.duration_seconds:.0f}s, "
            f"dry_run={dry_run})",
            flush=True,
        )

        await session.start()
        async for event in session.events():
            if isinstance(event, TickSkippedEvent):
                if event.reason == "low_motion":
                    print(
                        f"  t=+{virtual_clock.elapsed_seconds():5.1f}s "
                        f"[L0 skip: low_motion] frame #{event.frame_sequence}",
                        flush=True,
                    )
            elif isinstance(event, DecisionEvent):
                consecutive_errors = 0
                outcome = event.outcome
                decision_input_tokens += outcome.input_tokens
                decision_latencies.append(outcome.latency_seconds)
                if outcome.gameplay_active:
                    gameplay_active_ticks += 1
                if outcome.notable_event:
                    notable_event_ticks += 1
                if outcome.needs_video:
                    needs_video_ticks += 1

                raw_route_counter[outcome.model_route.value] += 1
                effective_route = event.effective_route or outcome.model_route
                effective_route_counter[effective_route.value] += 1
                route_reason_counter[event.route_reason or "unknown"] += 1

                route_label = (
                    f"{outcome.model_route.value}({outcome.model_route_confidence:.2f})"
                    f"->{effective_route.value}({event.route_reason})"
                    if effective_route is not outcome.model_route
                    else f"{effective_route.value}({outcome.model_route_confidence:.2f},{event.route_reason})"
                )
                prob_suffix = ""
                if outcome.model_route_probabilities:
                    p_str = outcome.cumulative_route_confidence(ModelRoute.STRONG_ADVICE)
                    p_adv = outcome.cumulative_route_confidence(ModelRoute.TACTICAL_ADVICE)
                    p_spk = outcome.cumulative_route_confidence(ModelRoute.FAST_COMPANION)
                    prob_suffix = f" [P>={p_str:.2f}/{p_adv:.2f}/{p_spk:.2f}]"
                print(
                    f"  t=+{virtual_clock.elapsed_seconds():5.1f}s "
                    f"[Decision {outcome.latency_seconds:.2f}s] "
                    f"active={outcome.gameplay_active}({outcome.gameplay_active_confidence:.2f}) "
                    f"notable={outcome.notable_event}({outcome.notable_event_confidence:.2f}) "
                    f"route={route_label}{prob_suffix} state={outcome.needs_state_update}({outcome.needs_state_update_confidence:.2f}) "
                    f"vid={outcome.needs_video}({outcome.needs_video_confidence:.2f})",
                    flush=True,
                )
            elif isinstance(event, ReplyCompletedEvent):
                result = event.result
                reply_cost = compute_token_cost_usd(
                    result.model,
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                )
                reply_cost_by_route[event.route.value] = (
                    reply_cost_by_route.get(event.route.value, 0.0) + reply_cost
                )
                sanitized_text = sanitize_text_for_speech(result.text)
                tts_char_count = len(sanitized_text)
                tts_cost = compute_tts_cost_usd(tts_char_count)
                has_markdown = bool(MARKDOWN_PATTERN.search(result.text))
                has_micro = bool(MICRO_COACHING_PATTERN.search(result.text))

                record = ReplyRecord(
                    video_offset_seconds=case.start_offset_seconds
                    + virtual_clock.elapsed_seconds(),
                    frame_sequence=event.frame_sequence,
                    route=event.route.value,
                    tier=event.tier,
                    model=result.model,
                    ttft_seconds=result.ttft_s,
                    total_seconds=result.total_s,
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    reasoning_tokens=result.reasoning_tokens,
                    cached_tokens=result.cached_tokens,
                    image_tokens=result.image_tokens,
                    char_count=len(result.text.strip()),
                    tts_char_count=tts_char_count,
                    cost_usd=reply_cost,
                    tts_cost_usd=tts_cost,
                    has_markdown=has_markdown,
                    has_micro_flag=has_micro,
                    text=result.text.strip(),
                )
                replies.append(record)
                ttft_display = (
                    f"{result.ttft_s:.2f}s" if result.ttft_s is not None else "n/a"
                )
                print(
                    f"    -> [{event.route.value} / {result.model}] "
                    f"ttft={ttft_display} total={result.total_s:.2f}s "
                    f"chars={record.char_count} in={result.input_tokens} "
                    f"out={result.output_tokens}(think={result.reasoning_tokens}) "
                    f"cost=${reply_cost:.4f} | {record.text}",
                    flush=True,
                )
            elif isinstance(event, StateUpdatedEvent):
                notes_input_tokens += event.input_tokens
                notes_output_tokens += event.output_tokens
                notes_final_markdown = event.notes_markdown
                print(
                    f"    -> [Notes {event.latency_seconds:.2f}s] "
                    f"chars={len(event.notes_markdown)} in={event.input_tokens} "
                    f"out={event.output_tokens}",
                    flush=True,
                )
            elif isinstance(event, SessionErrorEvent):
                cleaned_message = redact_secrets(event.message, settings)
                errors.append(f"[{event.stage}] {cleaned_message}")
                consecutive_errors += 1
                print(
                    f"    !! [Error:{event.stage}] {cleaned_message}",
                    flush=True,
                )
                if consecutive_errors >= 3:
                    aborted_reason = (
                        f"Aborted after {consecutive_errors} consecutive errors: "
                        f"{cleaned_message}"
                    )
                    await session.stop(reason="consecutive_errors")
                    break
            elif isinstance(event, SessionStatusEvent):
                if event.status.value == "stopped":
                    print(
                        f"  [{case.case_id}] Stopped (reason={event.reason})",
                        flush=True,
                    )

        snapshot = session.snapshot()
        await session.stop()

    if aborted_reason is not None:
        raise RuntimeError(aborted_reason)

    wall_duration_seconds = time.perf_counter() - wall_started
    simulated_duration_seconds = max(
        capture_source.simulated_video_span_seconds,
        min(case.duration_seconds, virtual_clock.elapsed_seconds()),
    )
    hourly_scale_factor = (
        3600.0 / simulated_duration_seconds if simulated_duration_seconds > 0 else 0.0
    )

    decision_cost_usd = compute_token_cost_usd(
        decision_model_name,
        input_tokens=decision_input_tokens,
        output_tokens=0,
    )
    notes_cost_usd = compute_token_cost_usd(
        utility_model_name,
        input_tokens=notes_input_tokens,
        output_tokens=notes_output_tokens,
    )
    tts_spoken_chars = sum(item.tts_char_count for item in replies)
    tts_list_cost_usd = compute_tts_cost_usd(tts_spoken_chars, multiplier=1.0)
    tts_real_cost_usd = compute_tts_cost_usd(
        tts_spoken_chars, multiplier=SEED_TTS_REAL_CHINESE_MULTIPLIER
    )

    fast_cost_usd = reply_cost_by_route.get(ModelRoute.FAST_COMPANION.value, 0.0)
    medium_cost_usd = reply_cost_by_route.get(ModelRoute.TACTICAL_ADVICE.value, 0.0)
    strong_cost_usd = reply_cost_by_route.get(ModelRoute.STRONG_ADVICE.value, 0.0)
    total_slice_cost_usd = (
        decision_cost_usd
        + fast_cost_usd
        + medium_cost_usd
        + strong_cost_usd
        + notes_cost_usd
        + tts_real_cost_usd
    )

    projected_hourly_breakdown = {
        "decision": decision_cost_usd * hourly_scale_factor,
        "fast": fast_cost_usd * hourly_scale_factor,
        "medium": medium_cost_usd * hourly_scale_factor,
        "strong": strong_cost_usd * hourly_scale_factor,
        "notes": notes_cost_usd * hourly_scale_factor,
        "tts": tts_real_cost_usd * hourly_scale_factor,
    }
    projected_hourly_total = sum(projected_hourly_breakdown.values())

    fast_ttfts = [
        item.ttft_seconds
        for item in replies
        if item.route == ModelRoute.FAST_COMPANION.value
        and item.ttft_seconds is not None
    ]
    medium_ttfts = [
        item.ttft_seconds
        for item in replies
        if item.route == ModelRoute.TACTICAL_ADVICE.value
        and item.ttft_seconds is not None
    ]
    strong_ttfts = [
        item.ttft_seconds
        for item in replies
        if item.route == ModelRoute.STRONG_ADVICE.value
        and item.ttft_seconds is not None
    ]
    all_ttfts = [
        item.ttft_seconds for item in replies if item.ttft_seconds is not None
    ]
    avg_reply_chars = (
        statistics.mean(item.char_count for item in replies) if replies else 0.0
    )

    return CaseReplayReport(
        case_id=case.case_id,
        game_name=case.game_name,
        pacing_mode=pacing_mode.value,
        video_escalation_mode=video_escalation_mode.value,
        start_offset_seconds=case.start_offset_seconds,
        requested_duration_seconds=case.duration_seconds,
        simulated_duration_seconds=simulated_duration_seconds,
        wall_duration_seconds=wall_duration_seconds,
        total_ticks_evaluated=snapshot.ticks_completed + snapshot.ticks_skipped,
        ticks_completed=snapshot.ticks_completed,
        ticks_skipped=snapshot.ticks_skipped,
        motion_ticks_skipped=snapshot.motion_ticks_skipped,
        decisions_made=snapshot.decisions_made,
        gameplay_active_ticks=gameplay_active_ticks,
        notable_event_ticks=notable_event_ticks,
        needs_video_ticks=needs_video_ticks,
        video_escalations=snapshot.video_escalations,
        routes_downgraded=snapshot.routes_downgraded,
        raw_route_counts=dict(raw_route_counter),
        effective_route_counts=dict(effective_route_counter),
        route_reason_counts=dict(route_reason_counter),
        replies_completed=snapshot.replies_completed,
        state_updates_completed=snapshot.state_updates_completed,
        errors_count=snapshot.errors_count,
        decision_input_tokens=decision_input_tokens,
        decision_latency_median_seconds=_median(decision_latencies),
        decision_cost_usd=decision_cost_usd,
        reply_cost_by_route_usd=dict(reply_cost_by_route),
        notes_input_tokens=notes_input_tokens,
        notes_output_tokens=notes_output_tokens,
        notes_cost_usd=notes_cost_usd,
        notes_final_chars=len(notes_final_markdown),
        notes_final_markdown=notes_final_markdown,
        tts_spoken_chars=tts_spoken_chars,
        tts_list_cost_usd=tts_list_cost_usd,
        tts_real_cost_usd=tts_real_cost_usd,
        total_slice_cost_usd=total_slice_cost_usd,
        hourly_scale_factor=hourly_scale_factor,
        projected_hourly_total_usd=projected_hourly_total,
        projected_hourly_breakdown_usd=projected_hourly_breakdown,
        fast_ttft_median_seconds=_median(fast_ttfts),
        fast_ttft_p95_seconds=_percentile(fast_ttfts, 0.95),
        medium_ttft_median_seconds=_median(medium_ttfts),
        strong_ttft_median_seconds=_median(strong_ttfts),
        all_ttft_median_seconds=_median(all_ttfts),
        avg_reply_chars=avg_reply_chars,
        markdown_leak_count=sum(1 for item in replies if item.has_markdown),
        micro_flag_count=sum(1 for item in replies if item.has_micro_flag),
        expect_zero_replies=case.expect_zero_replies,
        errors=errors,
        replies=replies,
    )


def _format_optional_seconds(value: float | None) -> str:
    return f"{value:.2f}s" if value is not None else "—"


def render_markdown_report(
    reports: list[CaseReplayReport],
    *,
    settings: Settings,
    virtual_interval_seconds: float,
    video_escalation_mode: VideoEscalationMode,
    enable_motion_gate: bool,
    dry_run: bool,
    generated_at: str,
) -> str:
    """Render a comprehensive Markdown report with hourly cost breakdown and samples."""
    lines: list[str] = [
        "# Task 009 Step 9d — Recorded Replay Cost & Behavior Report",
        "",
        f"- **Generated:** `{generated_at}`",
        f"- **Mode:** `{'DRY-RUN (no API calls)' if dry_run else 'LIVE GEMINI API'}`",
        f"- **Models:** Decision=`{settings.gemini_decision_model}` | "
        f"Utility=`{settings.gemini_utility_model or settings.gemini_model}` | "
        f"Fast=`{settings.gemini_model}` | "
        f"Medium=`{settings.gemini_medium_model}` | "
        f"Strong=`{settings.gemini_strong_model}`",
        f"- **Settings:** virtual_interval=`{virtual_interval_seconds:.1f}s`, "
        f"motion_gate=`{enable_motion_gate}`, "
        f"video_mode=`{video_escalation_mode.value}`, "
        f"TTS=`{settings.tts_model}` (`speed={settings.tts_speed}`, real Chinese factor=`{SEED_TTS_REAL_CHINESE_MULTIPLIER}x`)",
        f"- **Task 008 Baseline (Dota 2 60.6-min live MVP):** **`${TASK_008_HOURLY_BASELINE_USD:.2f}/hr`** "
        "(Notes `$2.64` + Neon `$1.84` + TTS `$0.15` + Decision `$0.06` + Fast `$0.04`)",
        "",
        "## 1. Cross-Game Replay Summary",
        "",
        "| Case | Pacing | Sim / Wall | Ticks (L0 Skip%) | Decisions | Replies (F / M / S) | Downgrades | Video Esc | Notes | Fast TTFT (med/p95) | Avg Chars | Slice USD | **Projected $/hr** | vs 008 |",
        "|---|---|---|---:|---:|---|---:|---:|---:|---|---:|---:|---:|---:|",
    ]

    for report in reports:
        skip_pct = (
            100.0 * report.motion_ticks_skipped / report.total_ticks_evaluated
            if report.total_ticks_evaluated > 0
            else 0.0
        )
        fast_count = sum(
            1 for item in report.replies if item.route == ModelRoute.FAST_COMPANION.value
        )
        medium_count = sum(
            1 for item in report.replies if item.route == ModelRoute.TACTICAL_ADVICE.value
        )
        strong_count = sum(
            1 for item in report.replies if item.route == ModelRoute.STRONG_ADVICE.value
        )
        vs_baseline = (
            f"{((report.projected_hourly_total_usd / TASK_008_HOURLY_BASELINE_USD) - 1.0) * 100.0:+.1f}%"
            if not dry_run
            else "—"
        )
        lines.append(
            f"| `{report.case_id}` | `{report.pacing_mode}` | "
            f"{report.simulated_duration_seconds / 60.0:.1f}m / {report.wall_duration_seconds:.0f}s | "
            f"{report.total_ticks_evaluated} ({report.motion_ticks_skipped}, {skip_pct:.0f}%) | "
            f"{report.decisions_made} | "
            f"{report.replies_completed} ({fast_count}/{medium_count}/{strong_count}) | "
            f"{report.routes_downgraded} | {report.video_escalations} | "
            f"{report.state_updates_completed} | "
            f"{_format_optional_seconds(report.fast_ttft_median_seconds)} / {_format_optional_seconds(report.fast_ttft_p95_seconds)} | "
            f"{report.avg_reply_chars:.1f} | "
            f"`${report.total_slice_cost_usd:.4f}` | "
            f"**`${report.projected_hourly_total_usd:.2f}/hr`** | {vs_baseline} |"
        )

    lines.extend(
        [
            "",
            "## 2. Projected 60-Minute Cost Breakdown (USD / hour)",
            "",
            "| Case | Decision 2 | Fast (`3.5-flash`) | Medium (`Helium`) | Strong (`Neon`) | Notes (`3.5-flash`) | TTS (`1.85x` real) | **Total $/hr** |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
            f"| *Task 008 Dota 2 Live Baseline* | `${TASK_008_BREAKDOWN_USD['decision']:.3f}` | `${TASK_008_BREAKDOWN_USD['fast']:.3f}` | `${TASK_008_BREAKDOWN_USD['medium']:.3f}` | `${TASK_008_BREAKDOWN_USD['strong']:.3f}` | `${TASK_008_BREAKDOWN_USD['notes']:.3f}` | `${TASK_008_BREAKDOWN_USD['tts']:.3f}` | **`${TASK_008_HOURLY_BASELINE_USD:.2f}`** |",
        ]
    )

    for report in reports:
        breakdown = report.projected_hourly_breakdown_usd
        lines.append(
            f"| `{report.case_id}` | "
            f"`${breakdown['decision']:.3f}` | "
            f"`${breakdown['fast']:.3f}` | "
            f"`${breakdown['medium']:.3f}` | "
            f"`${breakdown['strong']:.3f}` | "
            f"`${breakdown['notes']:.3f}` | "
            f"`${breakdown['tts']:.3f}` | "
            f"**`${report.projected_hourly_total_usd:.2f}`** |"
        )

    lines.extend(["", "## 3. Per-Case Routing, Gating & Reply Transcripts", ""])
    for report in reports:
        zero_check = ""
        if report.expect_zero_replies:
            passed = report.replies_completed == 0
            zero_check = (
                f" — **Non-Game False-Positive Check: {'PASS (0 replies)' if passed else f'FAIL ({report.replies_completed} replies)'}**"
            )
        lines.extend(
            [
                f"### `{report.case_id}` — {report.game_name} (`pacing={report.pacing_mode}`){zero_check}",
                "",
                f"- **Decisions:** {report.decisions_made} (active={report.gameplay_active_ticks}, notable={report.notable_event_ticks}, needs_video={report.needs_video_ticks}, med latency={_format_optional_seconds(report.decision_latency_median_seconds)})",
                f"- **Raw Decision Routes:** `{report.raw_route_counts}`",
                f"- **Effective Post-L1 Routes:** `{report.effective_route_counts}`",
                f"- **L1 Route Reasons:** `{report.route_reason_counts}`",
                f"- **Quality Guardrails:** avg_chars=`{report.avg_reply_chars:.1f}`, markdown_leaks=`{report.markdown_leak_count}`, micro_coaching_flags=`{report.micro_flag_count}`, errors=`{report.errors_count}`",
                f"- **Notes:** updates=`{report.state_updates_completed}`, final_chars=`{report.notes_final_chars}`, in=`{report.notes_input_tokens}`, out=`{report.notes_output_tokens}`",
                "",
            ]
        )
        if report.notes_final_markdown:
            lines.append("**Final `current_state.md` notes:**")
            lines.append("```markdown")
            lines.append(report.notes_final_markdown)
            lines.append("```")
            lines.append("")

        if report.replies:
            lines.append(
                "| Video t | Route | Model | TTFT | Total | Chars | In / Out (Think) | Spoken Reply |"
            )
            lines.append("|---:|---|---|---:|---:|---:|---:|---|")
            for item in report.replies:
                safe_text = item.text.replace("|", "\\|").replace("\n", " ")
                lines.append(
                    f"| {item.video_offset_seconds:.0f}s | `{item.route}` | `{item.model}` | "
                    f"{_format_optional_seconds(item.ttft_seconds)} | {item.total_seconds:.2f}s | "
                    f"{item.char_count} | {item.input_tokens}/{item.output_tokens}({item.reasoning_tokens}) | {safe_text} |"
                )
            lines.append("")

        if report.errors:
            lines.append("**Errors:**")
            for error_line in report.errors:
                lines.append(f"- {error_line}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Replay recorded gameplay videos through WatchSession for Task 009 "
            "Step 9d cost, latency, and gating verification."
        )
    )
    parser.add_argument(
        "--cases",
        nargs="+",
        default=None,
        help="Optional subset of case IDs (e.g. 01_dota-2 02_counter-strike-2 03_the-bazaar 06_non-game-cute-dogs).",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Override slice duration (seconds) for all selected cases.",
    )
    parser.add_argument(
        "--start-offset",
        type=float,
        default=None,
        help="Override video start offset (seconds) for all selected cases.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=5.0,
        help="Virtual WatchSession heartbeat interval in seconds (default: 5.0).",
    )
    parser.add_argument(
        "--video-mode",
        choices=("dual_frame", "mp4", "off"),
        default="dual_frame",
        help="Video escalation mode when needs_video fires (default: dual_frame).",
    )
    parser.add_argument(
        "--no-motion-gate",
        action="store_true",
        help="Disable L0 FrameMotionGate to compare raw tick behavior.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Decode videos and exercise L0 motion gate locally with zero API calls.",
    )
    return parser.parse_args(argv)


def _select_cases(args: argparse.Namespace) -> list[ReplayCaseSpec]:
    by_id = {case.case_id: case for case in DEFAULT_REPLAY_CASES}
    if args.cases is None:
        selected = list(DEFAULT_REPLAY_CASES)
    else:
        selected = []
        for case_id in args.cases:
            if case_id in by_id:
                selected.append(by_id[case_id])
            else:
                metadata_path = TEST_CASES_DIR / case_id / "metadata.json"
                if not metadata_path.is_file():
                    raise SystemExit(f"Unknown test case: {case_id}")
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                selected.append(
                    ReplayCaseSpec(
                        case_id=case_id,
                        game_name=str(metadata.get("game_name", case_id)),
                        pacing_preference="auto",
                        start_offset_seconds=120.0,
                        duration_seconds=180.0,
                        expect_zero_replies=str(metadata.get("category", "")).startswith(
                            "non_gameplay"
                        ),
                    )
                )

    result: list[ReplayCaseSpec] = []
    for case in selected:
        result.append(
            ReplayCaseSpec(
                case_id=case.case_id,
                game_name=case.game_name,
                pacing_preference=case.pacing_preference,
                start_offset_seconds=(
                    args.start_offset
                    if args.start_offset is not None
                    else case.start_offset_seconds
                ),
                duration_seconds=(
                    args.duration
                    if args.duration is not None
                    else case.duration_seconds
                ),
                expect_zero_replies=case.expect_zero_replies,
                crop_browser_chrome=case.crop_browser_chrome,
            )
        )
    return result


async def _run_async(args: argparse.Namespace) -> int:
    settings = load_settings()
    cases = _select_cases(args)
    video_escalation_mode = VideoEscalationMode(args.video_mode)
    enable_motion_gate = not args.no_motion_gate

    model_engine: Engine
    if args.dry_run:
        model_engine = _DryRunNoOpEngine()
    else:
        model_engine = GeminiEngine.from_settings(settings)

    reports: list[CaseReplayReport] = []
    try:
        for case in cases:
            report = await replay_one_case(
                case,
                settings=settings,
                model_engine=model_engine,
                virtual_interval_seconds=args.interval,
                video_escalation_mode=video_escalation_mode,
                enable_motion_gate=enable_motion_gate,
                dry_run=args.dry_run,
            )
            reports.append(report)
    finally:
        await model_engine.aclose()

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    markdown_path = CAPTURES_DIR / f"replay-cost-{timestamp}.md"
    json_path = CAPTURES_DIR / f"replay-cost-{timestamp}.json"

    markdown_text = render_markdown_report(
        reports,
        settings=settings,
        virtual_interval_seconds=args.interval,
        video_escalation_mode=video_escalation_mode,
        enable_motion_gate=enable_motion_gate,
        dry_run=args.dry_run,
        generated_at=generated_at,
    )
    markdown_path.write_text(markdown_text, encoding="utf-8")
    json_payload: dict[str, Any] = {
        "generated_at": generated_at,
        "dry_run": args.dry_run,
        "virtual_interval_seconds": args.interval,
        "video_escalation_mode": video_escalation_mode.value,
        "enable_motion_gate": enable_motion_gate,
        "models": {
            "decision": settings.gemini_decision_model,
            "utility": settings.gemini_utility_model or settings.gemini_model,
            "fast": settings.gemini_model,
            "medium": settings.gemini_medium_model,
            "strong": settings.gemini_strong_model,
            "tts": settings.tts_model,
        },
        "reports": [asdict(report) for report in reports],
    }
    json_path.write_text(
        json.dumps(json_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print("\n=== Step 9d Replay Complete ===", flush=True)
    for report in reports:
        print(
            f"  {report.case_id:24s} | ticks={report.total_ticks_evaluated:3d} "
            f"(L0_skip={report.motion_ticks_skipped:2d}) | dec={report.decisions_made:3d} | "
            f"replies={report.replies_completed:2d} | notes={report.state_updates_completed:2d} | "
            f"proj=${report.projected_hourly_total_usd:.2f}/hr",
            flush=True,
        )
    print(f"Markdown report: {markdown_path}", flush=True)
    print(f"JSON report:     {json_path}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_console()
    args = _parse_args(argv)
    return asyncio.run(_run_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
