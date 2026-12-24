"""Terminal runner for the inner-layer Watch Loop.

Usage::

    # Dry-run first (~$0.0002/tick): capture + Decision 2 routing only
    uv --directory backend run python -m app.cli "The Bazaar" --dry-run --verbose

    # Full live companion mode (Decision 2 + Helium/Neon streaming + state files)
    uv --directory backend run python -m app.cli "The Bazaar" --verbose
"""

from __future__ import annotations

import argparse
import asyncio
import io
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from app.capture import CaptureConfig, CaptureError, ProcessCapture
from app.config import EngineName, Settings, load_settings
from app.encode import DEFAULT_MAX_SIDE
from app.engines import EngineError, create_engine, describe_configured_models
from app.session import (
    DecisionEvent,
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionConfig,
    SessionErrorEvent,
    SessionEvent,
    SessionRecorder,
    SessionSnapshot,
    SessionStatus,
    SessionStatusEvent,
    StateUpdatedEvent,
    TickSkippedEvent,
    VideoEscalationMode,
    WatchSession,
    default_session_log_path,
)
from app.state import (
    DEFAULT_GAME_SLUG,
    load_game_profile,
    resolve_pacing_mode,
    slugify_game_name,
)
from app.tts import TTSError, TTSStats, create_tts_consumer

if TYPE_CHECKING:
    from app.tts.consumer import SpeechConsumer

# Non-colliding terminal-focus-only controls (Windows msvcrt).
# Both half-width and Chinese IME full-width variants are accepted so keys work
# reliably even when Chinese IME is active in Windows Terminal / PowerShell.
PAUSE_TOGGLE_KEYS = frozenset({"[", "【"})
CANCEL_REPLY_KEYS = frozenset({"]", "】"})
MUTE_TOGGLE_KEYS = frozenset({"m", "M"})
SNAPSHOT_KEYS = frozenset({"\\", "、"})
QUIT_KEYS = frozenset({"\x1b", "\x03"})  # Esc, Ctrl+C
_EXTENDED_KEY_PREFIXES = frozenset({"\x00", "\xe0"})
_KEYBOARD_POLL_INTERVAL_SECONDS = 0.05

_STATUS_LABELS: dict[SessionStatus, str] = {
    SessionStatus.IDLE: "空闲",
    SessionStatus.RUNNING: "运行中",
    SessionStatus.PAUSED: "已暂停",
    SessionStatus.STOPPING: "停止中",
    SessionStatus.STOPPED: "已停止",
}

_ROUTE_LABELS: dict[ModelRoute, str] = {
    ModelRoute.NONE_SILENT: "沉默",
    ModelRoute.FAST_COMPANION: "陪玩",
    ModelRoute.TACTICAL_ADVICE: "建议",
    ModelRoute.STRONG_ADVICE: "教练",
}


def _configure_utf8_streams() -> None:
    """Reconfigure standard output streams to UTF-8 on Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _format_clock(epoch_seconds: float | None = None) -> str:
    """Format an epoch timestamp as local ``HH:MM:SS``."""
    timestamp = (
        datetime.now()
        if epoch_seconds is None
        else datetime.fromtimestamp(epoch_seconds)
    )
    return timestamp.strftime("%H:%M:%S")


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser for ``python -m app.cli``."""
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Run the GameAssistance Watch Loop directly in the terminal.",
    )
    parser.add_argument(
        "window_name",
        nargs="?",
        help="Part of the target game window title (substring match).",
    )
    parser.add_argument(
        "--hwnd",
        type=int,
        default=None,
        help="Win32 window handle (HWND) to capture instead of window_name.",
    )
    parser.add_argument(
        "--game",
        type=str,
        default=None,
        help="Optional game name or slug for games/<slug>/ (defaults to window_name).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=None,
        help="Seconds to wait after each completed tick before the next. Default: 5.0 (or profile.json).",
    )
    parser.add_argument(
        "--cooldown",
        type=float,
        default=None,
        help="Override minimum seconds between spoken replies (defaults to the active pacing preset).",
    )
    parser.add_argument(
        "--tactical-cooldown",
        type=float,
        default=None,
        help="Override minimum seconds between medium/tactical advice replies.",
    )
    parser.add_argument(
        "--strong-cooldown",
        type=float,
        default=None,
        help="Override minimum seconds between strong macro-coach replies.",
    )
    parser.add_argument(
        "--fast-min-conf",
        type=float,
        default=None,
        help="Override L1 cumulative speaking confidence floor (0.0 to 1.0) for fast_companion.",
    )
    parser.add_argument(
        "--tactical-min-conf",
        type=float,
        default=None,
        help="Override L1 cumulative advice confidence floor (0.0 to 1.0) for tactical_advice.",
    )
    parser.add_argument(
        "--strong-min-conf",
        type=float,
        default=None,
        help="Override L1 strong_advice confidence floor (0.0 to 1.0).",
    )
    parser.add_argument(
        "--motion-ratio",
        type=float,
        default=None,
        help="Override L0 minimum changed-pixel ratio (0.0 to 1.0) to trigger evaluation.",
    )
    parser.add_argument(
        "--pacing",
        choices=("auto", "fast", "balanced", "strategy"),
        default="auto",
        help="Game tempo preset controlling silence gating, cooldowns, and note budgets. Default: auto.",
    )
    parser.add_argument(
        "--video-mode",
        choices=("dual_frame", "mp4", "off"),
        default="dual_frame",
        help="Temporal escalation mode when needs_video triggers. Default: dual_frame.",
    )
    parser.add_argument(
        "--no-motion-gate",
        action="store_true",
        help="Disable L0 local pixel-difference motion gating.",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=4.0,
        help="Target capture FPS for the frame buffer. Default: 4.0.",
    )
    parser.add_argument(
        "--max-side",
        type=int,
        default=DEFAULT_MAX_SIDE,
        help=f"Maximum frame/JPEG side in pixels. Default: {DEFAULT_MAX_SIDE}.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print decision probabilities, latency, token usage, skips, and state updates.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Capture + Decision 2 only (disables reply and state-update LLM calls).",
    )
    parser.add_argument(
        "--no-decision",
        action="store_true",
        help="Disable Decisions API gating and fall back to direct companion ticks.",
    )
    parser.add_argument(
        "--no-state-update",
        action="store_true",
        help="Disable utility-tier visual notes_markdown updates.",
    )
    parser.add_argument(
        "--engine",
        choices=("gemini", "openrouter", "openai"),
        default=None,
        help="Override the configured engine (gemini, openrouter, or openai) without editing .env.",
    )
    parser.add_argument(
        "--fast-model",
        type=str,
        default=None,
        help="Override the fast companion model ID (supports vendor/model OpenRouter slugs even in gemini mode).",
    )
    parser.add_argument(
        "--utility-model",
        type=str,
        default=None,
        help="Override the utility state-notes model ID.",
    )
    parser.add_argument(
        "--medium-model",
        type=str,
        default=None,
        help="Override the medium tactical-advice model ID.",
    )
    parser.add_argument(
        "--strong-model",
        type=str,
        default=None,
        help="Override the strong macro-coach model ID.",
    )
    parser.add_argument(
        "--session-log",
        type=Path,
        default=None,
        help="Custom output path for the incremental session JSON log (default: captures/sessions/session-<time>-<game>.json).",
    )
    parser.add_argument(
        "--no-session-log",
        action="store_true",
        help="Disable automatic session JSON file recording.",
    )
    parser.add_argument(
        "--no-tts",
        action="store_true",
        help="Disable TTS voice output and run in text-only mode.",
    )
    parser.add_argument(
        "--tts-voice",
        type=str,
        default=None,
        help="Override TTS_VOICE without editing .env.",
    )
    parser.add_argument(
        "--tts-speed",
        type=float,
        default=None,
        help="Override TTS_SPEED (0.25 to 4.0) without editing .env.",
    )
    return parser


def build_configs(
    arguments: argparse.Namespace,
) -> tuple[CaptureConfig, SessionConfig]:
    """Validate CLI arguments and build immutable ``CaptureConfig`` & ``SessionConfig``."""
    if bool(arguments.window_name) == (arguments.hwnd is not None):
        raise ValueError("Specify exactly one of window_name or --hwnd.")

    capture_config = CaptureConfig(
        window_name=arguments.window_name,
        window_hwnd=arguments.hwnd,
        capture_fps=arguments.fps,
        frame_max_side=arguments.max_side,
        video_max_side=arguments.max_side,
    )

    raw_game_name = arguments.game or arguments.window_name or DEFAULT_GAME_SLUG
    game_slug = slugify_game_name(raw_game_name)
    profile = load_game_profile(game_slug)
    pacing_mode = resolve_pacing_mode(arguments.pacing, profile)
    config_overrides: dict[str, Any] = dict(profile.tuning_overrides_dict)
    config_overrides.update(
        {
            "game_name": game_slug,
            "jpeg_max_side": arguments.max_side,
            "video_escalation_mode": VideoEscalationMode(arguments.video_mode),
            "enable_decision": not arguments.no_decision,
            "enable_reply": not arguments.dry_run,
            "enable_state_updates": not (
                arguments.dry_run or arguments.no_state_update
            ),
            "enable_match_bootstrap": not (
                arguments.dry_run or arguments.no_state_update
            ),
        }
    )
    if arguments.no_motion_gate:
        config_overrides["enable_motion_gate"] = False
    if arguments.interval is not None:
        config_overrides["interval_seconds"] = arguments.interval
    if arguments.cooldown is not None:
        config_overrides["min_reply_interval_seconds"] = arguments.cooldown
    if getattr(arguments, "tactical_cooldown", None) is not None:
        config_overrides["min_tactical_reply_interval_seconds"] = (
            arguments.tactical_cooldown
        )
    if getattr(arguments, "strong_cooldown", None) is not None:
        config_overrides["min_strong_reply_interval_seconds"] = (
            arguments.strong_cooldown
        )
    if getattr(arguments, "fast_min_conf", None) is not None:
        config_overrides["fast_route_min_confidence"] = arguments.fast_min_conf
    if getattr(arguments, "tactical_min_conf", None) is not None:
        config_overrides["tactical_route_min_confidence"] = (
            arguments.tactical_min_conf
        )
    if getattr(arguments, "strong_min_conf", None) is not None:
        config_overrides["strong_route_min_confidence"] = arguments.strong_min_conf
    if getattr(arguments, "motion_ratio", None) is not None:
        config_overrides["motion_min_changed_pixel_ratio"] = arguments.motion_ratio

    session_config = SessionConfig.for_pacing(pacing_mode, **config_overrides)
    return capture_config, session_config


def apply_settings_overrides(
    settings: Settings, arguments: argparse.Namespace
) -> Settings:
    """Apply CLI ``--engine`` and per-tier ``--*-model`` overrides cleanly."""
    updates: dict[str, Any] = {}
    target_engine: EngineName = (
        arguments.engine if arguments.engine is not None else settings.engine
    )
    if arguments.engine is not None:
        updates["engine"] = arguments.engine

    fast_override = getattr(arguments, "fast_model", None)
    utility_override = getattr(arguments, "utility_model", None)
    medium_override = getattr(arguments, "medium_model", None)
    strong_override = getattr(arguments, "strong_model", None)

    if target_engine == "openrouter":
        if fast_override:
            updates["openrouter_model"] = fast_override
        if utility_override:
            updates["openrouter_utility_model"] = utility_override
        if medium_override:
            updates["openrouter_medium_model"] = medium_override
        if strong_override:
            updates["openrouter_strong_model"] = strong_override
    elif target_engine == "openai":
        if fast_override:
            updates["openai_model"] = fast_override
        if medium_override:
            updates["openai_medium_model"] = medium_override
        if strong_override:
            updates["openai_strong_model"] = strong_override
    else:
        if fast_override:
            updates["gemini_model"] = fast_override
        if utility_override:
            updates["gemini_utility_model"] = utility_override
        if medium_override:
            updates["gemini_medium_model"] = medium_override
        if strong_override:
            updates["gemini_strong_model"] = strong_override

    return settings.model_copy(update=updates) if updates else settings


class TerminalRenderer:
    """Formats ``WatchSession`` events and snapshots cleanly for terminal output."""

    def __init__(
        self,
        *,
        verbose: bool = False,
        dry_run: bool = False,
        stream: TextIO | None = None,
    ) -> None:
        self._verbose = verbose
        self._dry_run = dry_run
        self._stream = stream
        self._streaming_reply_id: int | None = None

    def _out(self) -> TextIO:
        return sys.stdout if self._stream is None else self._stream

    def _write_line(self, text: str) -> None:
        output = self._out()
        if self._streaming_reply_id is not None:
            output.write("\n")
            self._streaming_reply_id = None
        output.write(f"{text}\n")
        output.flush()

    def print_banner(
        self,
        *,
        target_label: str,
        engine_name: EngineName,
        session: WatchSession,
        interactive_keys: bool,
        tts_status: str = "关",
        models_summary: Mapping[str, str | None] | None = None,
        session_log_path: Path | None = None,
    ) -> None:
        """Print startup configuration summary and active keyboard controls."""
        config = session.config
        profile = session.profile
        mode_text = "dry-run（仅决策，不生成回复与笔记）" if self._dry_run else "实时陪玩"
        wiki_text = "自定义 wiki.md" if profile.has_custom_wiki else "无（零配置通用模式）"
        template_text = (
            "自定义 state_template.md"
            if profile.has_custom_template
            else "内置跨游戏通用模板"
        )

        lines = [
            "=== GameAssistance Watch Loop ===",
            f"目标窗口：{target_label} | 游戏档案：{profile.game_slug}",
            (
                f"引擎：{engine_name} | 模式：{mode_text} | "
                f"决策门控：{'开' if config.enable_decision else '关'} | "
                f"笔记刷新：{'开' if config.enable_state_updates else '关'} | 语音：{tts_status}"
            ),
        ]
        if models_summary is not None:
            lines.append(
                f"模型：decision={models_summary.get('decision') or '关'} | "
                f"utility={models_summary.get('utility')} | "
                f"fast={models_summary.get('fast')} | "
                f"medium={models_summary.get('medium')} | "
                f"strong={models_summary.get('strong')}"
            )
        lines.extend(
            [
                f"节拍：interval={config.interval_seconds:.1f}s | 节奏档：{config.pacing_mode} | "
                f"冷却：{config.min_reply_interval_seconds:.0f}/{config.min_tactical_reply_interval_seconds:.0f}/{config.min_strong_reply_interval_seconds:.0f}s | "
                f"L1门槛：fast>={config.fast_route_min_confidence:.2f} tac>={config.tactical_route_min_confidence:.2f} str>={config.strong_route_min_confidence:.2f}",
                f"运动门控：{'开' if config.enable_motion_gate else '关'} (ratio>={config.motion_min_changed_pixel_ratio:.3f}) | "
                f"时序：{config.video_escalation_mode} | 长边：{config.jpeg_max_side}px",
                f"知识档案：{wiki_text} | 状态模板：{template_text}",
                f"状态落盘：{profile.current_state_markdown_path}",
            ]
        )
        if session_log_path is not None:
            lines.append(f"会话日志：{session_log_path}（实时增量落盘）")
        if interactive_keys:
            lines.append(
                "终端快捷键（仅终端聚焦时生效）：[ 暂停/恢复 | ] 打断回复/语音 | m 静音/取消静音 | \\ 查看快照 | Esc / Ctrl+C 退出"
            )
        else:
            lines.append("退出方式：按 Ctrl+C 停止并清理抓屏进程")
        lines.append("---------------------------------")
        self._write_line("\n".join(lines))

    def print_notice(self, message: str) -> None:
        """Print a timestamped informational notice."""
        self._write_line(f"[{_format_clock()}] [提示] {message}")

    def print_snapshot(self, snapshot: SessionSnapshot) -> None:
        """Print a readable runtime and match-state snapshot."""
        status_label = _STATUS_LABELS.get(snapshot.status, str(snapshot.status))
        reply_age = (
            f"{snapshot.last_reply_age_seconds:.1f}s 前"
            if snapshot.last_reply_age_seconds is not None
            else "尚未发言"
        )
        decision_summary = "无"
        if snapshot.last_decision is not None:
            decision = snapshot.last_decision
            decision_summary = (
                f"gameplay={decision.gameplay_active}({decision.gameplay_active_confidence:.2f}) "
                f"route={decision.model_route}({decision.model_route_confidence:.2f}) "
                f"update={decision.needs_state_update} video={decision.needs_video}"
            )

        lines = [
            f"[{_format_clock()}] === Session Snapshot ({snapshot.game_slug}) ===",
            f"状态：{status_label} ({snapshot.status}) | 最新帧号：{snapshot.last_frame_sequence} | 上次发言：{reply_age}",
            (
                f"统计：ticks={snapshot.ticks_completed} skipped={snapshot.ticks_skipped} "
                f"decisions={snapshot.decisions_made} replies={snapshot.replies_completed} "
                f"cancelled={snapshot.replies_cancelled} state_updates={snapshot.state_updates_completed} "
                f"errors={snapshot.errors_count}"
            ),
            f"最近决策：{decision_summary}",
            snapshot.context_markdown.rstrip(),
            "========================================",
        ]
        self._write_line("\n".join(lines))

    def print_summary(
        self,
        snapshot: SessionSnapshot,
        *,
        tts_stats: TTSStats | None = None,
    ) -> None:
        """Print a concise one-line exit summary after the session stops."""
        summary_line = (
            f"[{_format_clock()}] [汇总] ticks={snapshot.ticks_completed} "
            f"skipped={snapshot.ticks_skipped}(motion={snapshot.motion_ticks_skipped}) "
            f"decisions={snapshot.decisions_made} replies={snapshot.replies_completed} "
            f"downgrades={snapshot.routes_downgraded} video_esc={snapshot.video_escalations} "
            f"cancelled={snapshot.replies_cancelled} "
            f"state_updates={snapshot.state_updates_completed} errors={snapshot.errors_count}"
        )
        if tts_stats is not None:
            ttfa_suffix = (
                f" tts_ttfa={tts_stats.last_ttfa_seconds:.2f}s"
                if tts_stats.last_ttfa_seconds is not None
                else ""
            )
            summary_line += (
                f" | tts_sent={tts_stats.sentences_synthesized} "
                f"tts_int={tts_stats.interrupts_count} "
                f"tts_err={tts_stats.errors_count}{ttfa_suffix}"
            )
        self._write_line(summary_line)

    def render_event(self, event: SessionEvent) -> None:
        """Render one ``SessionEvent`` to the terminal."""
        if isinstance(event, ReplyStartedEvent):
            output = self._out()
            if self._streaming_reply_id is not None:
                output.write("\n")
            route_label = _ROUTE_LABELS.get(event.route, str(event.route))
            output.write(
                f"[{_format_clock(event.timestamp_epoch)}] "
                f"[{route_label}/{event.tier}] "
            )
            output.flush()
            self._streaming_reply_id = event.reply_id
            return

        if isinstance(event, ReplyTextDeltaEvent):
            output = self._out()
            output.write(event.text)
            output.flush()
            return

        if isinstance(event, ReplyCompletedEvent):
            output = self._out()
            result = event.result
            if self._verbose:
                ttft_text = (
                    f"{result.ttft_s:.2f}s" if result.ttft_s is not None else "n/a"
                )
                scene_parts = [f"event=#{event.frame_sequence}"]
                if event.scene_to_first_text_seconds is not None:
                    scene_parts.append(
                        f"scene_ttft={event.scene_to_first_text_seconds:.2f}s"
                    )
                if event.scene_to_done_seconds is not None:
                    scene_parts.append(
                        f"scene_total={event.scene_to_done_seconds:.2f}s"
                    )
                if event.used_video_escalation:
                    scene_parts.append(f"media={event.media_count}")
                scene_prefix = " ".join(scene_parts)
                output.write(
                    f"\n  └─ {scene_prefix} model={result.model} ttft={ttft_text} "
                    f"total={result.total_s:.2f}s in={result.input_tokens} "
                    f"out={result.output_tokens} think={result.reasoning_tokens}\n"
                )
            else:
                if event.scene_to_first_text_seconds is not None:
                    output.write(
                        f" (#{event.frame_sequence}, {event.scene_to_first_text_seconds:.1f}s)\n"
                    )
                else:
                    output.write("\n")
            output.flush()
            self._streaming_reply_id = None
            return

        if isinstance(event, ReplyCancelledEvent):
            output = self._out()
            output.write(" [已打断]\n")
            output.flush()
            self._streaming_reply_id = None
            return

        if isinstance(event, SessionStatusEvent):
            status_label = _STATUS_LABELS.get(event.status, str(event.status))
            self._write_line(
                f"[{_format_clock(event.timestamp_epoch)}] "
                f"[状态] {status_label} ({event.reason})"
            )
            return

        if isinstance(event, TickSkippedEvent):
            if self._verbose:
                self._write_line(
                    f"[{_format_clock(event.timestamp_epoch)}] "
                    f"[跳过] reason={event.reason} frame={event.frame_sequence}"
                )
            return

        if isinstance(event, DecisionEvent):
            if self._verbose or self._dry_run:
                outcome = event.outcome
                if outcome.used_decision_api:
                    route_text = f"{outcome.model_route}({outcome.model_route_confidence:.2f})"
                    if (
                        event.effective_route is not None
                        and event.effective_route is not outcome.model_route
                    ):
                        reason_suffix = (
                            f":{event.route_reason}" if event.route_reason else ""
                        )
                        route_text += f"->{event.effective_route}({reason_suffix.lstrip(':')})"
                    if outcome.model_route_probabilities:
                        p_strong = outcome.cumulative_route_confidence(
                            ModelRoute.STRONG_ADVICE
                        )
                        p_advice = outcome.cumulative_route_confidence(
                            ModelRoute.TACTICAL_ADVICE
                        )
                        p_speak = outcome.cumulative_route_confidence(
                            ModelRoute.FAST_COMPANION
                        )
                        route_text += f"[P>={p_strong:.2f}/{p_advice:.2f}/{p_speak:.2f}]"
                    self._write_line(
                        f"[{_format_clock(event.timestamp_epoch)}] "
                        f"[决策 #{event.frame_sequence}] "
                        f"active={outcome.gameplay_active}({outcome.gameplay_active_confidence:.2f}) "
                        f"notable={outcome.notable_event}({outcome.notable_event_confidence:.2f}) "
                        f"state={outcome.needs_state_update}({outcome.needs_state_update_confidence:.2f}) "
                        f"route={route_text} "
                        f"video={outcome.needs_video}({outcome.needs_video_confidence:.2f}) "
                        f"| {outcome.latency_seconds:.2f}s in={outcome.input_tokens} img={outcome.image_tokens}"
                    )
                else:
                    self._write_line(
                        f"[{_format_clock(event.timestamp_epoch)}] "
                        f"[决策 #{event.frame_sequence}] fallback -> route={outcome.model_route}"
                    )
            return

        if isinstance(event, StateUpdatedEvent):
            if self._verbose:
                line_count = len(event.notes_markdown.splitlines())
                self._write_line(
                    f"[{_format_clock(event.timestamp_epoch)}] "
                    f"[状态已更新 #{event.frame_sequence}] "
                    f"{line_count} 行 ({len(event.notes_markdown)} 字) -> {event.markdown_path.name} "
                    f"| {event.latency_seconds:.2f}s in={event.input_tokens} out={event.output_tokens}"
                )
            return

        if isinstance(event, SessionErrorEvent):
            level = "错误" if event.recoverable else "致命错误"
            self._write_line(
                f"[{_format_clock(event.timestamp_epoch)}] "
                f"[{level}:{event.stage}] {event.message}"
            )


async def setup_tts_consumer(
    arguments: argparse.Namespace,
    settings: Settings,
    renderer: TerminalRenderer,
) -> tuple[SpeechConsumer | None, str]:
    """Create and warm up ``SpeechConsumer`` when voice output is active.

    Gracefully falls back to text-only mode if ``OPENROUTER_API_KEY`` is absent
    or the local audio output device cannot be opened.
    """
    if arguments.dry_run:
        return None, "关 (dry-run)"
    if arguments.no_tts:
        return None, "关 (--no-tts)"
    if settings.openrouter_api_key is None:
        renderer.print_notice("未配置 OPENROUTER_API_KEY，本次以纯文字模式运行。")
        return None, "关 (未配置 Key)"

    speech_consumer = create_tts_consumer(
        settings,
        voice=arguments.tts_voice,
        speed=arguments.tts_speed,
        on_error=lambda message: renderer.print_notice(f"语音异常（已跳过）：{message}"),
    )
    try:
        speech_consumer.warmup_player()
    except TTSError as error:
        await speech_consumer.aclose()
        renderer.print_notice(f"本地音频设备不可用（{error}），本次以纯文字模式运行。")
        return None, "关 (音频设备不可用)"

    short_model = speech_consumer.config.model.split("/")[-1]
    return speech_consumer, f"开 ({short_model})"


async def dispatch_key_command(
    key: str,
    session: WatchSession,
    renderer: TerminalRenderer,
    *,
    speech_consumer: SpeechConsumer | None = None,
) -> bool:
    """Handle one single-character terminal key command.

    Returns ``True`` when the user requested quit (``Esc`` / ``Ctrl+C``).
    """
    if key in PAUSE_TOGGLE_KEYS:
        if session.status is SessionStatus.PAUSED:
            session.resume()
        elif session.status is SessionStatus.RUNNING:
            session.pause()
        return False

    if key in CANCEL_REPLY_KEYS:
        reply_cancelled = await session.cancel_reply()
        tts_interrupted = (
            await speech_consumer.interrupt(reason="user_cancel")
            if speech_consumer is not None
            else False
        )
        if not reply_cancelled and not tts_interrupted:
            renderer.print_notice("当前没有正在输出的回复或语音。")
        elif not reply_cancelled and tts_interrupted:
            renderer.print_notice("[语音已打断]")
        return False

    if key in MUTE_TOGGLE_KEYS:
        if speech_consumer is None:
            renderer.print_notice("当前未启用语音输出。")
        else:
            muted = await speech_consumer.toggle_mute()
            renderer.print_notice("[语音已静音]" if muted else "[语音已恢复]")
        return False

    if key in SNAPSHOT_KEYS:
        renderer.print_snapshot(session.snapshot())
        return False

    if key in QUIT_KEYS:
        await session.stop(reason="user_stop")
        return True

    return False


def _supports_windows_keyboard() -> bool:
    """Return ``True`` when running in an interactive Windows TTY with ``msvcrt``."""
    if os.name != "nt":
        return False
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, OSError, ValueError):
        return False


async def _poll_keyboard_controls(
    session: WatchSession,
    renderer: TerminalRenderer,
    *,
    speech_consumer: SpeechConsumer | None = None,
) -> None:
    """Poll non-blocking Windows console keys until cancelled or session quits."""
    import msvcrt

    while session.status not in (SessionStatus.STOPPING, SessionStatus.STOPPED):
        while msvcrt.kbhit():
            key = msvcrt.getwch()
            if key in _EXTENDED_KEY_PREFIXES:
                # Drain the second scancode character of arrow/function keys so
                # special keys never masquerade as normal characters.
                if msvcrt.kbhit():
                    msvcrt.getwch()
                continue
            should_quit = await dispatch_key_command(
                key,
                session,
                renderer,
                speech_consumer=speech_consumer,
            )
            if should_quit:
                return
        await asyncio.sleep(_KEYBOARD_POLL_INTERVAL_SECONDS)


async def run_cli(arguments: argparse.Namespace) -> None:
    """Run one Watch Loop terminal session until stopped or target window closes."""
    capture_config, session_config = build_configs(arguments)

    settings = apply_settings_overrides(load_settings(), arguments)
    models_summary = describe_configured_models(settings)

    model_engine = create_engine(settings)
    capture_source = ProcessCapture(capture_config)
    session = WatchSession(
        capture_source,
        model_engine,
        session_config,
        owns_capture=True,
        owns_engine=True,
    )

    interactive_keys = _supports_windows_keyboard()
    renderer = TerminalRenderer(verbose=arguments.verbose, dry_run=arguments.dry_run)
    target_label = (
        f'"{capture_config.window_name}"'
        if capture_config.window_name is not None
        else f"HWND {capture_config.window_hwnd}"
    )

    session_recorder: SessionRecorder | None = None
    if not arguments.no_session_log:
        log_path = (
            arguments.session_log
            if arguments.session_log is not None
            else default_session_log_path(game_slug=session.profile.game_slug)
        )
        session_recorder = SessionRecorder(
            log_path,
            target_label=target_label,
            game_slug=session.profile.game_slug,
            engine_name=settings.engine,
            models_metadata={
                **models_summary,
                "tts": None if arguments.no_tts else settings.tts_model,
            },
            session_config=session.config,
        )

    speech_consumer: SpeechConsumer | None = None
    consumer_task: asyncio.Task[None] | None = None
    tts_task: asyncio.Task[None] | None = None
    keyboard_task: asyncio.Task[None] | None = None
    session_started = False

    async def consume_events() -> None:
        async for event in session.events():
            renderer.render_event(event)
            if session_recorder is not None:
                session_recorder.record_event(
                    event,
                    match_state_snapshot=session.match_state.to_dict(),
                )

    try:
        speech_consumer, tts_status = await setup_tts_consumer(
            arguments,
            settings,
            renderer,
        )

        consumer_task = asyncio.create_task(consume_events(), name="cli-event-consumer")
        if speech_consumer is not None:
            tts_task = asyncio.create_task(
                speech_consumer.run(session.events()),
                name="cli-tts-consumer",
            )
        await asyncio.sleep(0)  # Register both subscribers before start() emits RUNNING.

        renderer.print_banner(
            target_label=target_label,
            engine_name=settings.engine,
            session=session,
            interactive_keys=interactive_keys,
            tts_status=tts_status,
            models_summary=models_summary,
            session_log_path=(
                session_recorder.output_path if session_recorder is not None else None
            ),
        )
        await session.start()
        session_started = True
        if session_recorder is not None:
            session_recorder.flush()
        if interactive_keys:
            keyboard_task = asyncio.create_task(
                _poll_keyboard_controls(
                    session,
                    renderer,
                    speech_consumer=speech_consumer,
                ),
                name="cli-keyboard-poller",
            )
        await consumer_task
    except asyncio.CancelledError:
        await session.stop(reason="user_stop")
        raise
    finally:
        if keyboard_task is not None and not keyboard_task.done():
            keyboard_task.cancel()
            await asyncio.gather(keyboard_task, return_exceptions=True)

        await session.stop(reason="user_stop")

        if consumer_task is not None and not consumer_task.done():
            await asyncio.gather(consumer_task, return_exceptions=True)

        if tts_task is not None and not tts_task.done():
            tts_task.cancel()
            await asyncio.gather(tts_task, return_exceptions=True)

        final_tts_stats: TTSStats | None = None
        if speech_consumer is not None:
            final_tts_stats = speech_consumer.stats()
            await speech_consumer.aclose()

        if session_started:
            final_snapshot = session.snapshot()
            if session_recorder is not None:
                saved_path = session_recorder.finalize(
                    final_snapshot, tts_stats=final_tts_stats
                )
                renderer.print_notice(f"会话日志已保存：{saved_path}")
            renderer.print_summary(final_snapshot, tts_stats=final_tts_stats)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entry point guarded for Windows ``multiprocessing`` ``spawn`` safety."""
    _configure_utf8_streams()
    parser = build_parser()
    arguments = parser.parse_args(argv)

    try:
        asyncio.run(run_cli(arguments))
    except KeyboardInterrupt:
        print("\nInterrupted; watch session stopped.", flush=True)
    except (CaptureError, EngineError, TTSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
