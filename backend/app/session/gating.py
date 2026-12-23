"""Two-layer Watch Loop silence gating, 4-route cascade downgrade, and rate limits.

Layer 0 (``FrameMotionGate``):
    Downsamples each live BGR frame to a blurred ``64x36`` grayscale thumbnail
    and compares it against the last frame sent to ``Decision 2``. Static
    lobbies, pause overlays, and low-area particle shimmer (below
    ``min_changed_pixel_ratio``) are skipped locally before JPEG encoding or
    any API call, while ``max_motion_skip_seconds`` guarantees a periodic
    heartbeat pass-through.

Layer 1 (``resolve_effective_route`` & ``should_update_match_notes``):
    Applies deterministic post-decision confidence floors, ``notable_event``
    checks, per-tier cooldowns, and graceful cascade downgrades
    (``strong_advice -> tactical_advice -> fast_companion -> none_silent``) so
    low-confidence ticks never burn slow flagship reasoning calls.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from app.session.types import DecisionOutcome, ModelRoute, SessionConfig

DEFAULT_THUMBNAIL_WIDTH = 64
DEFAULT_THUMBNAIL_HEIGHT = 36


@dataclass(frozen=True)
class MotionGateResult:
    """Result of one L0 local perceptual frame-difference check."""

    should_evaluate: bool
    reason: str
    changed_pixel_ratio: float
    seconds_since_last_pass: float | None


@dataclass(frozen=True)
class RouteResolution:
    """Post-decision L1 routing verdict after confidence, cooldown, and downgrade gates."""

    requested_route: ModelRoute
    effective_route: ModelRoute
    was_downgraded: bool
    reason: str


def _to_blurred_thumbnail(
    image_bgr: np.ndarray,
    *,
    thumbnail_width: int,
    thumbnail_height: int,
) -> np.ndarray:
    """Convert any BGR/BGRA/grayscale frame into a small smoothed grayscale grid."""
    if image_bgr.ndim == 2:
        grayscale = image_bgr
    elif image_bgr.ndim == 3 and image_bgr.shape[2] == 4:
        grayscale = cv2.cvtColor(image_bgr, cv2.COLOR_BGRA2GRAY)
    elif image_bgr.ndim == 3 and image_bgr.shape[2] == 3:
        grayscale = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    else:
        raise ValueError(
            f"Expected 2D grayscale or 3D BGR/BGRA image array (got shape {image_bgr.shape!r})."
        )

    resized = cv2.resize(
        grayscale,
        (thumbnail_width, thumbnail_height),
        interpolation=cv2.INTER_AREA,
    )
    return cv2.GaussianBlur(resized, (3, 3), 0)


class FrameMotionGate:
    """Stateful L0 perceptual motion gate filtering static screens and particle noise.

    The reference thumbnail stays pinned to the **last frame that passed** to
    ``Decision 2`` rather than the most recent skipped frame, so gradual
    cumulative changes cannot slip underneath the threshold indefinitely.
    """

    def __init__(
        self,
        *,
        pixel_delta_threshold: int = 12,
        min_changed_pixel_ratio: float = 0.025,
        max_motion_skip_seconds: float = 30.0,
        thumbnail_width: int = DEFAULT_THUMBNAIL_WIDTH,
        thumbnail_height: int = DEFAULT_THUMBNAIL_HEIGHT,
    ) -> None:
        if pixel_delta_threshold < 1 or pixel_delta_threshold > 255:
            raise ValueError(
                f"pixel_delta_threshold must be between 1 and 255 (got {pixel_delta_threshold!r})."
            )
        if not (0.0 <= min_changed_pixel_ratio <= 1.0):
            raise ValueError(
                "min_changed_pixel_ratio must be between 0.0 and 1.0 "
                f"(got {min_changed_pixel_ratio!r})."
            )
        if max_motion_skip_seconds < 0.0:
            raise ValueError(
                f"max_motion_skip_seconds must be non-negative (got {max_motion_skip_seconds!r})."
            )
        if thumbnail_width < 4 or thumbnail_height < 4:
            raise ValueError("Thumbnail dimensions must be at least 4x4 pixels.")

        self._pixel_delta_threshold = pixel_delta_threshold
        self._min_changed_pixel_ratio = min_changed_pixel_ratio
        self._max_motion_skip_seconds = max_motion_skip_seconds
        self._thumbnail_width = thumbnail_width
        self._thumbnail_height = thumbnail_height
        self._reference_thumbnail: np.ndarray | None = None
        self._last_passed_monotonic: float | None = None

    def reset(self) -> None:
        """Clear stored reference state so the next frame always evaluates."""
        self._reference_thumbnail = None
        self._last_passed_monotonic = None

    def evaluate(
        self,
        image_bgr: np.ndarray,
        *,
        now_monotonic: float,
    ) -> MotionGateResult:
        """Return whether ``image_bgr`` changed enough to run JPEG encode & Decision 2."""
        current_thumbnail = _to_blurred_thumbnail(
            image_bgr,
            thumbnail_width=self._thumbnail_width,
            thumbnail_height=self._thumbnail_height,
        )

        if self._reference_thumbnail is None or self._last_passed_monotonic is None:
            self._reference_thumbnail = current_thumbnail
            self._last_passed_monotonic = now_monotonic
            return MotionGateResult(
                should_evaluate=True,
                reason="first_frame",
                changed_pixel_ratio=1.0,
                seconds_since_last_pass=None,
            )

        absolute_delta = cv2.absdiff(current_thumbnail, self._reference_thumbnail)
        changed_pixel_ratio = float(
            np.mean(absolute_delta >= self._pixel_delta_threshold)
        )
        seconds_since_last_pass = max(0.0, now_monotonic - self._last_passed_monotonic)

        if changed_pixel_ratio >= self._min_changed_pixel_ratio:
            self._reference_thumbnail = current_thumbnail
            self._last_passed_monotonic = now_monotonic
            return MotionGateResult(
                should_evaluate=True,
                reason="motion_detected",
                changed_pixel_ratio=changed_pixel_ratio,
                seconds_since_last_pass=seconds_since_last_pass,
            )

        if (
            self._max_motion_skip_seconds > 0.0
            and seconds_since_last_pass >= self._max_motion_skip_seconds
        ):
            self._reference_thumbnail = current_thumbnail
            self._last_passed_monotonic = now_monotonic
            return MotionGateResult(
                should_evaluate=True,
                reason="heartbeat_refresh",
                changed_pixel_ratio=changed_pixel_ratio,
                seconds_since_last_pass=seconds_since_last_pass,
            )

        return MotionGateResult(
            should_evaluate=False,
            reason="low_motion",
            changed_pixel_ratio=changed_pixel_ratio,
            seconds_since_last_pass=seconds_since_last_pass,
        )


def resolve_effective_route(
    outcome: DecisionOutcome,
    *,
    config: SessionConfig,
    last_reply_age_seconds: float | None,
    last_tactical_reply_age_seconds: float | None,
    last_strong_reply_age_seconds: float | None,
) -> RouteResolution:
    """Resolve the final spoken route after confidence, notable-event, and cooldown gates.

    Applies a deterministic cascade downgrade when a heavier route fails its
    confidence threshold or per-tier cooldown:
    ``STRONG_ADVICE -> TACTICAL_ADVICE -> FAST_COMPANION -> NONE_SILENT``.
    """
    requested_route = outcome.model_route
    if not config.enable_reply:
        return RouteResolution(
            requested_route=requested_route,
            effective_route=ModelRoute.NONE_SILENT,
            was_downgraded=False,
            reason="reply_disabled",
        )
    if not outcome.gameplay_active:
        return RouteResolution(
            requested_route=requested_route,
            effective_route=ModelRoute.NONE_SILENT,
            was_downgraded=False,
            reason="inactive_gameplay",
        )
    speak_confidence = outcome.cumulative_route_confidence(ModelRoute.FAST_COMPANION)
    if requested_route is ModelRoute.NONE_SILENT:
        if (
            not outcome.model_route_probabilities
            or speak_confidence < config.fast_route_min_confidence
        ):
            return RouteResolution(
                requested_route=requested_route,
                effective_route=ModelRoute.NONE_SILENT,
                was_downgraded=False,
                reason="decision_silent",
            )
        # In a 4-way choice, speaking probability can exceed fast_route_min_confidence
        # (for example silent=0.25, tactical=0.24, strong=0.24, fast=0.27 -> P_speak=0.75)
        # even when silent wins plurality by 1%. Promote the strongest non-silent route.
        non_silent_candidates = [
            (route, probability)
            for route, probability in outcome.model_route_probabilities
            if route is not ModelRoute.NONE_SILENT
        ]
        if not non_silent_candidates:
            return RouteResolution(
                requested_route=requested_route,
                effective_route=ModelRoute.NONE_SILENT,
                was_downgraded=False,
                reason="decision_silent",
            )
        promoted_route = max(non_silent_candidates, key=lambda item: item[1])[0]
    else:
        promoted_route = None

    if (
        last_reply_age_seconds is not None
        and last_reply_age_seconds < config.min_reply_interval_seconds
    ):
        return RouteResolution(
            requested_route=requested_route,
            effective_route=ModelRoute.NONE_SILENT,
            was_downgraded=False,
            reason="global_cooldown",
        )

    # Provider-neutral fallback (when Decisions API is disabled or unsupported)
    # already passed global cooldown and carries synthetic 1.0 confidences.
    if not outcome.used_decision_api:
        return RouteResolution(
            requested_route=requested_route,
            effective_route=requested_route,
            was_downgraded=False,
            reason="fallback_approved",
        )

    if (
        config.require_notable_event
        and not outcome.notable_event
        and speak_confidence < config.notable_event_override_confidence
    ):
        return RouteResolution(
            requested_route=requested_route,
            effective_route=ModelRoute.NONE_SILENT,
            was_downgraded=False,
            reason="low_notable_event",
        )

    baseline_route = promoted_route if promoted_route is not None else requested_route
    candidate_route = baseline_route
    downgrade_reason: str | None = None

    if candidate_route is ModelRoute.STRONG_ADVICE:
        strong_confidence = outcome.cumulative_route_confidence(
            ModelRoute.STRONG_ADVICE
        )
        if strong_confidence < config.strong_route_min_confidence:
            candidate_route = ModelRoute.TACTICAL_ADVICE
            downgrade_reason = "downgraded_strong_confidence"
        elif (
            last_strong_reply_age_seconds is not None
            and last_strong_reply_age_seconds < config.min_strong_reply_interval_seconds
        ):
            candidate_route = ModelRoute.TACTICAL_ADVICE
            downgrade_reason = "downgraded_strong_cooldown"
        else:
            return RouteResolution(
                requested_route=requested_route,
                effective_route=ModelRoute.STRONG_ADVICE,
                was_downgraded=False,
                reason=(
                    "promoted_split_majority"
                    if promoted_route is not None
                    else "approved"
                ),
            )

    if candidate_route is ModelRoute.TACTICAL_ADVICE:
        tactical_confidence = outcome.cumulative_route_confidence(
            ModelRoute.TACTICAL_ADVICE
        )
        if tactical_confidence < config.tactical_route_min_confidence:
            candidate_route = ModelRoute.FAST_COMPANION
            downgrade_reason = downgrade_reason or "downgraded_tactical_confidence"
        elif (
            last_tactical_reply_age_seconds is not None
            and last_tactical_reply_age_seconds
            < config.min_tactical_reply_interval_seconds
        ):
            candidate_route = ModelRoute.FAST_COMPANION
            downgrade_reason = downgrade_reason or "downgraded_tactical_cooldown"
        else:
            return RouteResolution(
                requested_route=requested_route,
                effective_route=ModelRoute.TACTICAL_ADVICE,
                was_downgraded=(baseline_route is not ModelRoute.TACTICAL_ADVICE),
                reason=downgrade_reason
                or (
                    "promoted_split_majority"
                    if promoted_route is not None
                    else "approved"
                ),
            )

    # candidate_route is now ModelRoute.FAST_COMPANION.
    if speak_confidence < config.fast_route_min_confidence:
        return RouteResolution(
            requested_route=requested_route,
            effective_route=ModelRoute.NONE_SILENT,
            was_downgraded=False,
            reason="low_fast_confidence",
        )

    return RouteResolution(
        requested_route=requested_route,
        effective_route=ModelRoute.FAST_COMPANION,
        was_downgraded=(baseline_route is not ModelRoute.FAST_COMPANION),
        reason=downgrade_reason
        or (
            "promoted_split_majority" if promoted_route is not None else "approved"
        ),
    )


def should_update_match_notes(
    outcome: DecisionOutcome,
    *,
    config: SessionConfig,
    has_existing_notes: bool,
    last_state_update_age_seconds: float | None,
) -> bool:
    """Decide whether this tick should invoke the ``utility`` visual notes updater."""
    if not config.enable_state_updates or not outcome.gameplay_active:
        return False
    if not has_existing_notes:
        return True
    if not outcome.needs_state_update:
        return False
    if (
        outcome.used_decision_api
        and outcome.needs_state_update_confidence < config.state_update_min_confidence
    ):
        return False
    if (
        last_state_update_age_seconds is not None
        and last_state_update_age_seconds < config.min_state_update_interval_seconds
    ):
        return False
    return True
