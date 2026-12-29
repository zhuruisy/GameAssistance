"""Perception, profile reload, local HUD OCR, match bootstrap, and notes mixin."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from app.capture.base import CapturedFrame, CaptureError
from app.encode import encode_jpeg
from app.engines.base import (
    EngineError,
    StructuredJsonCapable,
    collect_stream,
)
from app.ocr.types import HudOcrReading
from app.session.bootstrap import MatchBootstrapResult, run_match_bootstrap
from app.session.prompts import build_state_update_request
from app.session.types import DecisionOutcome, StateUpdatedEvent
from app.state import (
    DEFAULT_GAME_SLUG,
    GameProfile,
    StateSource,
    load_game_profile,
    save_match_state,
)

_MAX_EMPTY_IN_GAME_BOOTSTRAP_ATTEMPTS = 2
_MAX_AUTO_BOOTSTRAP_ATTEMPTS_PER_MATCH = 8
DEFAULT_BACKGROUND_STATE_PERSIST_INTERVAL_SECONDS = 60.0


class WatchPerceptionMixin:
    """Profile reload, HUD OCR, match bootstrap, and match-notes methods."""

    def _rebuild_hud_ocr_runtime(self) -> None:
        """Initialize or clear ``HudOcrRuntime`` according to ``_profile.hud_regions``."""
        if self._config.enable_hud_ocr and self._profile.hud_regions:
            from app.ocr.runtime import HudOcrRuntime

            self._hud_ocr_runtime = HudOcrRuntime(
                self._profile.hud_regions,
                ocr_callable=self._ocr_callable,
                max_side=self._config.jpeg_max_side,
            )
        else:
            self._hud_ocr_runtime = None

    def reload_profile(self) -> GameProfile:
        """Reload ``games/<slug>/`` static files and refresh local HUD OCR regions."""
        self._profile = load_game_profile(
            self._config.game_name,
            games_directory=self._config.games_directory,
            default_language=self._reply_language,
        )
        self._rebuild_hud_ocr_runtime()
        return self._profile

    async def _persist_match_state(
        self,
        *,
        stage: str,
        force: bool = True,
    ) -> tuple[Path, Path] | None:
        """Atomically persist ``current_state.md`` and ``current_state.json`` off-thread.

        High-frequency background updates (OCR / ``gameplay_active``) pass
        ``force=False`` so disk writes coalesce to at most once every
        ``DEFAULT_BACKGROUND_STATE_PERSIST_INTERVAL_SECONDS`` while memory
        state updates stay immediate. Shutdown flushes any dirty snapshot.
        """
        now_monotonic = self._monotonic_clock()
        if (
            not force
            and self._last_state_persist_monotonic is not None
            and (now_monotonic - self._last_state_persist_monotonic)
            < DEFAULT_BACKGROUND_STATE_PERSIST_INTERVAL_SECONDS
        ):
            self._match_state_disk_dirty = True
            return (
                self._profile.current_state_markdown_path,
                self._profile.current_state_json_path,
            )
        try:
            paths = await asyncio.to_thread(
                save_match_state,
                self._match_state,
                self._profile,
                now_monotonic=now_monotonic,
            )
            self._last_state_persist_monotonic = self._monotonic_clock()
            self._match_state_disk_dirty = False
            self._state_persist_count += 1
            return paths
        except OSError as error:
            self._record_error(
                stage=stage,
                message=f"Failed to save match state: {error}",
                recoverable=True,
            )
            return None

    def _prepare_frame_and_ocr(
        self, frame: CapturedFrame, *, now_monotonic: float
    ) -> tuple[bytes | None, tuple[HudOcrReading, ...], str | None]:
        """Run L0 motion gate, JPEG encode, and optional local HUD OCR off-thread."""
        if self._config.enable_motion_gate:
            motion_result = self._motion_gate.evaluate(
                frame.image_bgr, now_monotonic=now_monotonic
            )
            if not motion_result.should_evaluate:
                return None, (), None

        jpeg_bytes = encode_jpeg(
            frame.image_bgr,
            max_side=self._config.jpeg_max_side,
            quality=self._config.jpeg_quality,
        )
        if self._hud_ocr_runtime is None:
            return jpeg_bytes, (), None

        try:
            readings = tuple(
                self._hud_ocr_runtime.read_changed_regions(frame.image_bgr)
            )
            return jpeg_bytes, readings, None
        except Exception as error:  # noqa: BLE001
            return jpeg_bytes, (), (str(error) or type(error).__name__)

    async def _apply_ocr_readings(
        self,
        *,
        frame_sequence: int,
        readings: tuple[HudOcrReading, ...],
    ) -> None:
        """Apply validated local OCR readings into ``MatchState`` and persist changes."""
        if not readings:
            return
        updated_monotonic = self._monotonic_clock()
        any_changed = False
        for reading in readings:
            previous_field = self._match_state.get_field(reading.field_name)
            written = self._match_state.set_field(
                reading.field_name,
                reading.value,
                label=reading.label,
                source=StateSource.OCR,
                frame_sequence=frame_sequence,
                confidence=reading.confidence,
                updated_at=updated_monotonic,
            )
            if written:
                current_field = self._match_state.get_field(reading.field_name)
                if previous_field is None or (
                    current_field is not None and current_field.has_previous_value
                ):
                    any_changed = True
        if not any_changed:
            return

        persisted_paths = await self._persist_match_state(stage="ocr", force=False)
        if persisted_paths is None:
            return
        markdown_path, _ = persisted_paths
        self._emit(
            StateUpdatedEvent(
                frame_sequence=frame_sequence,
                notes_markdown=self._match_state.notes_markdown,
                markdown_path=markdown_path,
                latency_seconds=0.0,
                input_tokens=0,
                output_tokens=0,
                timestamp_epoch=time.time(),
                match_state=self._match_state.to_dict(now_monotonic=updated_monotonic),
            )
        )

    async def _track_multi_match_bootstrap_reset(
        self,
        outcome: DecisionOutcome,
        *,
        frame_sequence: int,
        now_monotonic: float,
    ) -> None:
        """Reset completed match anchors after sustained non-gameplay lobby/menu time."""
        if outcome.gameplay_active_confidence < self._config.decision_min_confidence:
            return
        if outcome.gameplay_active:
            self._inactive_gameplay_since_monotonic = None
            return

        if self._inactive_gameplay_since_monotonic is None:
            self._inactive_gameplay_since_monotonic = now_monotonic
            return

        reset_threshold = self._config.bootstrap_reset_inactive_seconds
        if reset_threshold <= 0.0 or not self._bootstrap_completed:
            return

        inactive_duration = max(
            0.0, now_monotonic - self._inactive_gameplay_since_monotonic
        )
        if inactive_duration < reset_threshold:
            return

        self._bootstrap_completed = False
        self._last_bootstrap_result = None
        self._last_bootstrap_attempt_monotonic = None
        self._auto_bootstrap_attempts = 0
        self._empty_in_game_bootstrap_attempts = 0
        self._inactive_gameplay_since_monotonic = None
        removed_fields = self._match_state.clear_fields_by_source(StateSource.BOOTSTRAP)
        if not removed_fields:
            return

        persisted_paths = await self._persist_match_state(stage="bootstrap_reset")
        if persisted_paths is None:
            return
        markdown_path, _ = persisted_paths
        self._emit(
            StateUpdatedEvent(
                frame_sequence=frame_sequence,
                notes_markdown=self._match_state.notes_markdown,
                markdown_path=markdown_path,
                latency_seconds=0.0,
                input_tokens=0,
                output_tokens=0,
                timestamp_epoch=time.time(),
                match_state=self._match_state.to_dict(now_monotonic=now_monotonic),
            )
        )

    def _should_auto_calibrate_hud_ocr(self, outcome: DecisionOutcome) -> bool:
        """Check whether this tick should auto-calibrate missing ``hud_regions.json``."""
        return (
            self._config.enable_hud_ocr
            and self._config.enable_auto_hud_ocr_calibration
            and self._config.enable_state_updates
            and self._profile.game_slug != DEFAULT_GAME_SLUG
            and not self._profile.hud_regions
            and not self._auto_ocr_calibration_attempted
            and (self._bootstrap_completed or not self._config.enable_match_bootstrap)
            and outcome.gameplay_active
            and outcome.gameplay_active_confidence
            >= self._config.bootstrap_min_gameplay_confidence
            and not self._stop_signal.is_set()
            and self._not_paused_signal.is_set()
            and isinstance(self._model_engine, StructuredJsonCapable)
        )

    async def _auto_calibrate_hud_ocr(
        self,
        *,
        frame: CapturedFrame,
        frame_sequence: int,
    ) -> None:
        """Auto-calibrate ``hud_regions.json`` once on confirmed live gameplay and hot-mount OCR."""
        from app.ocr.calibrator import calibrate_hud_regions

        async with self._borrow_engine() as active_engine:
            calibration_task = asyncio.create_task(
                calibrate_hud_regions(
                    frame.image_bgr,
                    profile=self._profile,
                    model_engine=active_engine,
                    ocr_callable=self._ocr_callable,
                    max_side=self._config.jpeg_max_side,
                    save_empty=False,
                    language=self._reply_language,
                ),
                name=f"watch-auto-ocr-calibration-{frame_sequence}",
            )
            self._active_ocr_calibration_task = calibration_task
            try:
                calibration_result = await asyncio.wait_for(
                    calibration_task,
                    timeout=self._config.auto_hud_ocr_calibration_timeout_seconds,
                )
            except asyncio.CancelledError:
                if not calibration_task.done():
                    calibration_task.cancel()
                await asyncio.gather(calibration_task, return_exceptions=True)
                if self._stop_signal.is_set():
                    return
                current_task = asyncio.current_task()
                if current_task is not None and current_task.cancelling() > 0:
                    raise
                return
            except TimeoutError:
                self._auto_ocr_calibration_attempted = True
                self._record_error(
                    stage="ocr_calibration",
                    message=(
                        "Auto HUD OCR calibration timed out after "
                        f"{self._config.auto_hud_ocr_calibration_timeout_seconds:.1f}s."
                    ),
                    recoverable=True,
                )
                return
            except Exception as error:  # noqa: BLE001
                self._auto_ocr_calibration_attempted = True
                self._record_error(
                    stage="ocr_calibration",
                    message=f"Auto HUD OCR calibration failed: {error or type(error).__name__}",
                    recoverable=True,
                )
                return
            finally:
                self._active_ocr_calibration_task = None

        self._auto_ocr_calibration_attempted = True
        if self._stop_signal.is_set() or not calibration_result.regions:
            return

        self.reload_profile()
        if self._hud_ocr_runtime is None:
            return

        try:
            immediate_readings = tuple(
                await asyncio.to_thread(
                    self._hud_ocr_runtime.read_changed_regions,
                    frame.image_bgr,
                )
            )
        except Exception as error:  # noqa: BLE001
            self._record_error(
                stage="ocr",
                message=f"Local HUD OCR failed: {error or type(error).__name__}",
                recoverable=True,
            )
            return

        if immediate_readings and not self._stop_signal.is_set():
            await self._apply_ocr_readings(
                frame_sequence=frame_sequence,
                readings=immediate_readings,
            )

    def _should_auto_bootstrap(
        self, outcome: DecisionOutcome, *, now_monotonic: float
    ) -> bool:
        """Check whether this tick should automatically lock durable match anchors."""
        if (
            not self._config.enable_match_bootstrap
            or not self._config.enable_state_updates
            or self._bootstrap_completed
            or self._auto_bootstrap_attempts >= _MAX_AUTO_BOOTSTRAP_ATTEMPTS_PER_MATCH
            or self._stop_signal.is_set()
            or not self._not_paused_signal.is_set()
            or not isinstance(self._model_engine, StructuredJsonCapable)
        ):
            return False
        if (
            not outcome.gameplay_active
            or outcome.gameplay_active_confidence
            < self._config.bootstrap_min_gameplay_confidence
        ):
            return False
        if self._last_bootstrap_attempt_monotonic is not None:
            elapsed = max(0.0, now_monotonic - self._last_bootstrap_attempt_monotonic)
            if elapsed < self._config.bootstrap_retry_cooldown_seconds:
                return False
        return True

    async def bootstrap_match(
        self,
        *,
        force: bool = False,
        jpeg_bytes: bytes | None = None,
        frame_sequence: int | None = None,
    ) -> MatchBootstrapResult | None:
        """Lock durable match-level anchors (e.g. 5v5 roster & player identity)."""
        if self._bootstrap_completed and not force:
            return self._last_bootstrap_result

        resolved_jpeg = jpeg_bytes
        resolved_frame_sequence = frame_sequence
        if resolved_jpeg is None:
            if not self._check_capture_alive():
                raise CaptureError("Target game window is closed.")
            frame = self._capture_source.latest_frame()
            if not self._check_capture_alive():
                raise CaptureError("Target game window is closed.")
            if frame is None:
                raise CaptureError("No captured game frame is available yet.")
            resolved_frame_sequence = frame.sequence
            resolved_jpeg = await asyncio.to_thread(
                encode_jpeg,
                frame.image_bgr,
                max_side=self._config.jpeg_max_side,
                quality=self._config.jpeg_quality,
            )
        if resolved_frame_sequence is None:
            resolved_frame_sequence = (
                self._last_frame_sequence if self._last_frame_sequence is not None else 0
            )

        async with self._borrow_engine() as active_engine:
            bootstrap_task = asyncio.create_task(
                run_match_bootstrap(
                    profile=self._profile,
                    match_state=self._match_state,
                    jpeg_bytes=resolved_jpeg,
                    model_engine=active_engine,
                    now_monotonic=self._monotonic_clock(),
                    language=self._reply_language,
                ),
                name=f"watch-match-bootstrap-{resolved_frame_sequence}",
            )
            self._active_bootstrap_task = bootstrap_task
            try:
                result = await asyncio.wait_for(
                    bootstrap_task,
                    timeout=self._config.bootstrap_timeout_seconds,
                )
            except asyncio.CancelledError:
                if not bootstrap_task.done():
                    bootstrap_task.cancel()
                await asyncio.gather(bootstrap_task, return_exceptions=True)
                if self._stop_signal.is_set():
                    return None
                current_task = asyncio.current_task()
                if current_task is not None and current_task.cancelling() > 0:
                    raise
                return None
            except TimeoutError:
                self._last_bootstrap_attempt_monotonic = self._monotonic_clock()
                self._record_error(
                    stage="bootstrap",
                    message=(
                        "Match bootstrap timed out after "
                        f"{self._config.bootstrap_timeout_seconds:.1f}s."
                    ),
                    recoverable=True,
                )
                return None
            except (EngineError, ValueError) as error:
                self._last_bootstrap_attempt_monotonic = self._monotonic_clock()
                self._record_error(
                    stage="bootstrap",
                    message=str(error) or type(error).__name__,
                    recoverable=True,
                )
                return None
            finally:
                self._active_bootstrap_task = None

        if self._stop_signal.is_set():
            return None

        updated_monotonic = self._monotonic_clock()
        self._last_bootstrap_attempt_monotonic = updated_monotonic
        if not force:
            self._auto_bootstrap_attempts += 1
        written_field_names: set[str] = set()
        for anchor in result.anchored_fields:
            written = self._match_state.set_field(
                anchor.field_name,
                anchor.value,
                label=anchor.label,
                source=StateSource.BOOTSTRAP,
                frame_sequence=resolved_frame_sequence,
                confidence=anchor.confidence,
                min_confidence=self._config.bootstrap_min_field_confidence,
                updated_at=updated_monotonic,
                force=True,
            )
            if written:
                written_field_names.add(anchor.field_name)

        written_count = len(written_field_names)
        removed_draft_fields: list[str] = []
        if result.is_final_in_game_roster and written_count > 0:
            removed_draft_fields = self._match_state.clear_fields_by_source(
                StateSource.BOOTSTRAP,
                keep_fields=written_field_names,
            )
            self._empty_in_game_bootstrap_attempts = 0
            self._bootstrap_completed = True
        elif result.is_final_in_game_roster:
            # Minimal-HUD / single-player games may legitimately have zero durable
            # text anchors on screen; allow one retry for loading transitions, then
            # mark bootstrap complete so strong-tier calls do not loop every 60s.
            self._empty_in_game_bootstrap_attempts += 1
            if (
                self._empty_in_game_bootstrap_attempts
                >= _MAX_EMPTY_IN_GAME_BOOTSTRAP_ATTEMPTS
            ):
                self._bootstrap_completed = True
        else:
            self._empty_in_game_bootstrap_attempts = 0
            self._bootstrap_completed = False
        self._last_bootstrap_result = result

        if written_count > 0 or removed_draft_fields or force:
            persisted_paths = await self._persist_match_state(stage="bootstrap")
            if persisted_paths is not None:
                markdown_path, _ = persisted_paths
                self._emit(
                    StateUpdatedEvent(
                        frame_sequence=resolved_frame_sequence,
                        notes_markdown=self._match_state.notes_markdown,
                        markdown_path=markdown_path,
                        latency_seconds=result.latency_seconds,
                        input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens,
                        timestamp_epoch=time.time(),
                        match_state=self._match_state.to_dict(
                            now_monotonic=updated_monotonic
                        ),
                    )
                )
        return result

    async def _update_match_notes(
        self,
        *,
        frame_sequence: int,
        jpeg_bytes: bytes,
    ) -> bool:
        """Refresh ``notes_markdown`` with ``utility`` tier and persist atomically.

        Returns ``False`` only when interrupted by ``stop()``, else ``True``.
        """
        state_request = build_state_update_request(
            profile=self._profile,
            match_state=self._match_state,
            jpeg_bytes=jpeg_bytes,
            now_monotonic=self._monotonic_clock(),
            language=self._reply_language,
        )
        started_monotonic = time.perf_counter()
        async with self._borrow_engine() as active_engine:
            state_task = asyncio.create_task(
                collect_stream(active_engine.stream(state_request)),
                name=f"watch-state-update-{frame_sequence}",
            )
            self._active_state_task = state_task
            try:
                result = await asyncio.wait_for(
                    state_task,
                    timeout=self._config.state_update_timeout_seconds,
                )
            except asyncio.CancelledError:
                if not state_task.done():
                    state_task.cancel()
                await asyncio.gather(state_task, return_exceptions=True)
                if self._stop_signal.is_set():
                    return False
                current_task = asyncio.current_task()
                if current_task is not None and current_task.cancelling() > 0:
                    raise
                # Preempted cleanly by WatchSession.ask() while loop stays alive.
                return True
            except TimeoutError:
                self._last_state_update_monotonic = self._monotonic_clock()
                self._record_error(
                    stage="state_update",
                    message=(
                        "State update timed out after "
                        f"{self._config.state_update_timeout_seconds:.1f}s."
                    ),
                    recoverable=True,
                )
                return True
            except EngineError as error:
                self._last_state_update_monotonic = self._monotonic_clock()
                self._record_error(
                    stage="state_update",
                    message=str(error),
                    recoverable=True,
                )
                return True
            finally:
                self._active_state_task = None

        if self._stop_signal.is_set():
            return False

        if not result.text.strip():
            self._last_state_update_monotonic = self._monotonic_clock()
            self._record_error(
                stage="state_update",
                message="State updater returned empty notes.",
                recoverable=True,
            )
            return True

        updated_monotonic = self._monotonic_clock()
        updated_notes = self._match_state.update_notes(
            result.text,
            frame_sequence=frame_sequence,
            updated_at=updated_monotonic,
        )
        persisted_paths = await self._persist_match_state(stage="state_update")
        if persisted_paths is None:
            return True
        markdown_path, _ = persisted_paths

        latency_seconds = max(0.0, time.perf_counter() - started_monotonic)
        self._last_state_update_monotonic = updated_monotonic
        self._state_updates_completed += 1
        self._emit(
            StateUpdatedEvent(
                frame_sequence=frame_sequence,
                notes_markdown=updated_notes,
                markdown_path=markdown_path,
                latency_seconds=latency_seconds,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                timestamp_epoch=time.time(),
                match_state=self._match_state.to_dict(now_monotonic=updated_monotonic),
            )
        )
        return True
