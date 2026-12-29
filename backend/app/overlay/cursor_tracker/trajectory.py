"""Pure-Python cursor trajectory dataclasses, dwell clustering, and gesture analysis."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.overlay.schemas import normalize_box_2d, normalize_point_2d

CursorGestureKind = Literal["none", "single_dwell", "multi_dwell", "region_lasso"]

DEFAULT_SAMPLE_INTERVAL_SECONDS = 0.065
DEFAULT_FRAME_SNAPSHOT_INTERVAL_SECONDS = 0.25
DEFAULT_MAX_CACHED_KEYFRAMES = 8
DEFAULT_DWELL_CLUSTER_RADIUS = 0.038
DEFAULT_DWELL_MIN_DURATION_SECONDS = 0.18
DEFAULT_DWELL_MERGE_DISTANCE = 0.075
DEFAULT_CURSOR_ROI_FRACTION = 0.36
DEFAULT_CENTER_LOCK_TOLERANCE = 0.008


@dataclass(frozen=True)
class CursorSample:
    """One normalized cursor observation captured inside the target game window."""

    monotonic_seconds: float
    normalized_x: float
    normalized_y: float
    frame_sequence: int | None = None


@dataclass(frozen=True)
class CursorDwellTarget:
    """One extracted cursor dwell point paired with its ROI crop box."""

    target_index: int
    normalized_x: float
    normalized_y: float
    point_yx: tuple[int, int]
    dwell_duration_seconds: float
    roi_box_2d: tuple[int, int, int, int]
    nearest_frame_sequence: int | None = None


@dataclass(frozen=True)
class CursorGestureSummary:
    """Structured summary of cursor motion observed during a PTT or ask window."""

    gesture_kind: CursorGestureKind
    sample_count: int
    window_duration_seconds: float
    dwell_targets: tuple[CursorDwellTarget, ...] = ()
    lasso_box_2d: tuple[int, int, int, int] | None = None


@dataclass(frozen=True)
class SmartCursorCaptureBundle:
    """Ready-to-send media and bilingual context produced from a cursor window."""

    gesture: CursorGestureSummary
    primary_frame_bgr: Any | None
    primary_frame_sequence: int | None
    images_jpeg: tuple[bytes, ...]
    prompt_context_zh: str
    prompt_context_en: str


def _compute_roi_box_2d(
    normalized_x: float,
    normalized_y: float,
    *,
    roi_fraction: float,
) -> tuple[int, int, int, int]:
    half_span = max(0.08, min(0.45, float(roi_fraction) / 2.0))
    clamped_x = max(0.0, min(1.0, float(normalized_x)))
    clamped_y = max(0.0, min(1.0, float(normalized_y)))
    return normalize_box_2d(
        (
            round(max(0.0, clamped_y - half_span) * 1000),
            round(max(0.0, clamped_x - half_span) * 1000),
            round(min(1.0, clamped_y + half_span) * 1000),
            round(min(1.0, clamped_x + half_span) * 1000),
        )
    )


def _euclidean_distance(
    first_x: float,
    first_y: float,
    second_x: float,
    second_y: float,
) -> float:
    return math.hypot(first_x - second_x, first_y - second_y)


def _pick_representative_frame_sequence(
    samples: Sequence[CursorSample],
) -> int | None:
    sequences = [
        sample.frame_sequence
        for sample in samples
        if sample.frame_sequence is not None
    ]
    if not sequences:
        return None
    return sequences[len(sequences) // 2]


def _make_single_dwell_target(
    sample: CursorSample,
    *,
    target_index: int,
    dwell_duration_seconds: float,
    roi_fraction: float,
) -> CursorDwellTarget:
    clamped_x = max(0.0, min(1.0, float(sample.normalized_x)))
    clamped_y = max(0.0, min(1.0, float(sample.normalized_y)))
    return CursorDwellTarget(
        target_index=target_index,
        normalized_x=round(clamped_x, 4),
        normalized_y=round(clamped_y, 4),
        point_yx=normalize_point_2d((clamped_y * 1000.0, clamped_x * 1000.0)),
        dwell_duration_seconds=round(max(0.0, dwell_duration_seconds), 3),
        roi_box_2d=_compute_roi_box_2d(
            clamped_x, clamped_y, roi_fraction=roi_fraction
        ),
        nearest_frame_sequence=sample.frame_sequence,
    )


@dataclass
class _MutableDwellCluster:
    samples: list[CursorSample]

    @property
    def centroid_x(self) -> float:
        return sum(sample.normalized_x for sample in self.samples) / len(self.samples)

    @property
    def centroid_y(self) -> float:
        return sum(sample.normalized_y for sample in self.samples) / len(self.samples)

    @property
    def start_seconds(self) -> float:
        return min(sample.monotonic_seconds for sample in self.samples)

    @property
    def end_seconds(self) -> float:
        return max(sample.monotonic_seconds for sample in self.samples)

    @property
    def duration_seconds(self) -> float:
        return max(0.0, self.end_seconds - self.start_seconds)


def is_center_locked_camera_cursor(
    cursor_samples: Sequence[CursorSample],
    *,
    tolerance: float = DEFAULT_CENTER_LOCK_TOLERANCE,
) -> bool:
    """Return ``True`` when samples stay pinned at screen center (FPS/3D camera lock)."""
    clamped_samples = [
        (
            max(0.0, min(1.0, float(sample.normalized_x))),
            max(0.0, min(1.0, float(sample.normalized_y))),
        )
        for sample in cursor_samples
        if math.isfinite(sample.normalized_x) and math.isfinite(sample.normalized_y)
    ]
    if not clamped_samples:
        return False
    if len(clamped_samples) == 1:
        single_x, single_y = clamped_samples[0]
        return abs(single_x - 0.5) <= 0.006 and abs(single_y - 0.5) <= 0.006
    center_count = sum(
        1
        for normalized_x, normalized_y in clamped_samples
        if abs(normalized_x - 0.5) <= tolerance
        and abs(normalized_y - 0.5) <= tolerance
    )
    return (center_count / len(clamped_samples)) >= 0.85


def analyze_cursor_trajectory(
    cursor_samples: Sequence[CursorSample],
    *,
    roi_fraction: float = DEFAULT_CURSOR_ROI_FRACTION,
    cluster_radius: float = DEFAULT_DWELL_CLUSTER_RADIUS,
    min_dwell_duration_seconds: float = DEFAULT_DWELL_MIN_DURATION_SECONDS,
    merge_distance: float = DEFAULT_DWELL_MERGE_DISTANCE,
    allow_center_locked: bool = False,
) -> CursorGestureSummary:
    """Classify a cursor trajectory into dwell point(s) or a circling lasso."""
    valid_samples = sorted(
        (
            CursorSample(
                monotonic_seconds=float(sample.monotonic_seconds),
                normalized_x=max(0.0, min(1.0, float(sample.normalized_x))),
                normalized_y=max(0.0, min(1.0, float(sample.normalized_y))),
                frame_sequence=sample.frame_sequence,
            )
            for sample in cursor_samples
            if math.isfinite(sample.monotonic_seconds)
            and math.isfinite(sample.normalized_x)
            and math.isfinite(sample.normalized_y)
        ),
        key=lambda item: item.monotonic_seconds,
    )
    sample_count = len(valid_samples)
    if sample_count == 0:
        return CursorGestureSummary(
            gesture_kind="none",
            sample_count=0,
            window_duration_seconds=0.0,
        )

    window_duration_seconds = max(
        0.0,
        valid_samples[-1].monotonic_seconds - valid_samples[0].monotonic_seconds,
    )
    if not allow_center_locked and is_center_locked_camera_cursor(valid_samples):
        return CursorGestureSummary(
            gesture_kind="none",
            sample_count=sample_count,
            window_duration_seconds=round(window_duration_seconds, 3),
        )
    if sample_count == 1:
        return CursorGestureSummary(
            gesture_kind="single_dwell",
            sample_count=1,
            window_duration_seconds=0.0,
            dwell_targets=(
                _make_single_dwell_target(
                    valid_samples[0],
                    target_index=1,
                    dwell_duration_seconds=0.0,
                    roi_fraction=roi_fraction,
                ),
            ),
        )

    # 1. Segment contiguous samples staying within cluster_radius.
    raw_clusters: list[_MutableDwellCluster] = []
    for sample in valid_samples:
        if (
            raw_clusters
            and _euclidean_distance(
                sample.normalized_x,
                sample.normalized_y,
                raw_clusters[-1].centroid_x,
                raw_clusters[-1].centroid_y,
            )
            <= cluster_radius
        ):
            raw_clusters[-1].samples.append(sample)
        else:
            raw_clusters.append(_MutableDwellCluster(samples=[sample]))

    qualifying_clusters = [
        cluster
        for cluster in raw_clusters
        if cluster.duration_seconds >= min_dwell_duration_seconds
    ]

    # 2. Merge nearby dwell clusters so brief micro-jitters do not split one hover.
    merged_clusters: list[_MutableDwellCluster] = []
    for cluster in qualifying_clusters:
        matched_cluster: _MutableDwellCluster | None = None
        for existing in merged_clusters:
            if (
                _euclidean_distance(
                    cluster.centroid_x,
                    cluster.centroid_y,
                    existing.centroid_x,
                    existing.centroid_y,
                )
                <= merge_distance
            ):
                matched_cluster = existing
                break
        if matched_cluster is not None:
            matched_cluster.samples.extend(cluster.samples)
        else:
            merged_clusters.append(_MutableDwellCluster(samples=list(cluster.samples)))

    if merged_clusters:
        # Select top 2 strongest dwells, then order chronologically (#1 then #2).
        top_clusters = sorted(
            merged_clusters,
            key=lambda cluster: (-cluster.duration_seconds, cluster.start_seconds),
        )[:2]
        top_clusters.sort(key=lambda cluster: cluster.start_seconds)

        dwell_targets = tuple(
            CursorDwellTarget(
                target_index=position_index,
                normalized_x=round(cluster.centroid_x, 4),
                normalized_y=round(cluster.centroid_y, 4),
                point_yx=normalize_point_2d(
                    (cluster.centroid_y * 1000.0, cluster.centroid_x * 1000.0)
                ),
                dwell_duration_seconds=round(cluster.duration_seconds, 3),
                roi_box_2d=_compute_roi_box_2d(
                    cluster.centroid_x,
                    cluster.centroid_y,
                    roi_fraction=roi_fraction,
                ),
                nearest_frame_sequence=_pick_representative_frame_sequence(
                    cluster.samples
                ),
            )
            for position_index, cluster in enumerate(top_clusters, start=1)
        )
        gesture_kind: CursorGestureKind = (
            "multi_dwell" if len(dwell_targets) >= 2 else "single_dwell"
        )
        return CursorGestureSummary(
            gesture_kind=gesture_kind,
            sample_count=sample_count,
            window_duration_seconds=round(window_duration_seconds, 3),
            dwell_targets=dwell_targets,
        )

    # 3. Check for a continuous circling/lasso gesture when no dwell qualified.
    min_x = min(sample.normalized_x for sample in valid_samples)
    max_x = max(sample.normalized_x for sample in valid_samples)
    min_y = min(sample.normalized_y for sample in valid_samples)
    max_y = max(sample.normalized_y for sample in valid_samples)
    span_x = max_x - min_x
    span_y = max_y - min_y
    if 0.08 <= span_x <= 0.55 and 0.08 <= span_y <= 0.55:
        total_path_length = sum(
            _euclidean_distance(
                valid_samples[index - 1].normalized_x,
                valid_samples[index - 1].normalized_y,
                valid_samples[index].normalized_x,
                valid_samples[index].normalized_y,
            )
            for index in range(1, sample_count)
        )
        bounding_perimeter = 2.0 * (span_x + span_y)
        start_end_distance = _euclidean_distance(
            valid_samples[0].normalized_x,
            valid_samples[0].normalized_y,
            valid_samples[-1].normalized_x,
            valid_samples[-1].normalized_y,
        )
        max_span = max(span_x, span_y)
        is_closed_loop = (
            total_path_length >= 1.7 * max_span
            and total_path_length >= 0.65 * bounding_perimeter
            and start_end_distance <= max_span * 0.72
        )
        if is_closed_loop:
            lasso_box = normalize_box_2d(
                (
                    round(min_y * 1000.0),
                    round(min_x * 1000.0),
                    round(max_y * 1000.0),
                    round(max_x * 1000.0),
                )
            )
            center_x = (min_x + max_x) / 2.0
            center_y = (min_y + max_y) / 2.0
            representative_sequence = _pick_representative_frame_sequence(valid_samples)
            return CursorGestureSummary(
                gesture_kind="region_lasso",
                sample_count=sample_count,
                window_duration_seconds=round(window_duration_seconds, 3),
                dwell_targets=(
                    CursorDwellTarget(
                        target_index=1,
                        normalized_x=round(center_x, 4),
                        normalized_y=round(center_y, 4),
                        point_yx=normalize_point_2d(
                            (center_y * 1000.0, center_x * 1000.0)
                        ),
                        dwell_duration_seconds=round(window_duration_seconds, 3),
                        roi_box_2d=lasso_box,
                        nearest_frame_sequence=representative_sequence,
                    ),
                ),
                lasso_box_2d=lasso_box,
            )

    # 4. Quick tap fallback: choose the lowest-velocity sample.
    best_index = 0
    best_speed = float("inf")
    for index in range(1, sample_count):
        previous = valid_samples[index - 1]
        current = valid_samples[index]
        elapsed_seconds = max(1e-4, current.monotonic_seconds - previous.monotonic_seconds)
        speed = (
            _euclidean_distance(
                previous.normalized_x,
                previous.normalized_y,
                current.normalized_x,
                current.normalized_y,
            )
            / elapsed_seconds
        )
        if speed < best_speed:
            best_speed = speed
            best_index = index
    chosen_sample = valid_samples[best_index]
    return CursorGestureSummary(
        gesture_kind="single_dwell",
        sample_count=sample_count,
        window_duration_seconds=round(window_duration_seconds, 3),
        dwell_targets=(
            _make_single_dwell_target(
                chosen_sample,
                target_index=1,
                dwell_duration_seconds=0.0,
                roi_fraction=roi_fraction,
            ),
        ),
    )
