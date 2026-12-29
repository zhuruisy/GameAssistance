"""Shared literal aliases, bounds constants, and validators for Smart Overlay schemas."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Literal

SemanticAssetCategory = Literal[
    "weapon",
    "armor",
    "magic",
    "consumable",
    "utility",
    "economy",
    "reroll",
    "defense",
    "quest",
]
ItemRecommendationStatus = Literal["owned", "buy_now", "next", "situational"]
SpatialAnnotationStyle = Literal["pulse_ring", "pointer_arrow", "avoid_cross"]
SpatialAnnotationTone = Literal["recommend", "warning", "info"]
AffixDiffAction = Literal["keep", "reroll", "upgrade"]
AssetResolutionSource = Literal["screen_crop", "catalog_cache", "semantic_badge"]

PathInterpolation = Literal["straight", "curve"]
PathLineStyle = Literal["solid", "dashed", "animated_flow"]
TextOverlayPlacement = Literal["cover", "beside"]
TranslatedTextTone = Literal["neutral", "ally", "enemy", "highlight"]
ZoneOverlayShape = Literal["rect", "ellipse"]

WinConditionVerdict = Literal["fight", "poke", "farm_avoid", "retreat", "smoke_gank"]
ThreatPriority = Literal["kill_first", "interrupt", "kite_avoid"]
OverlayPersistencePolicy = Literal[
    "standard",
    "ephemeral",
    "reference_card",
    "scene_bound",
    "pinned_countdown",
]

MAX_INLINE_IMAGE_DATA_URL_CHARS = 750_000
MIN_BOX_SPAN_UNITS = 4
_INLINE_IMAGE_DATA_URL_PATTERN = re.compile(
    r"^data:image/(?:jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=]+$"
)


def normalize_point_2d(raw_point: Sequence[int | float]) -> tuple[int, int]:
    """Validate and clamp a ``[y, x]`` coordinate pair into ``[0, 1000]``."""
    if isinstance(raw_point, (str, bytes)) or not isinstance(raw_point, Sequence):
        raise ValueError("point must be a 2-element sequence [y, x].")
    if len(raw_point) != 2:
        raise ValueError(f"point must contain exactly 2 coordinates (got {len(raw_point)}).")

    clamped_values: list[int] = []
    for coordinate in raw_point:
        if (
            isinstance(coordinate, bool)
            or not isinstance(coordinate, (int, float))
            or not math.isfinite(float(coordinate))
        ):
            raise ValueError(
                f"point coordinates must be finite numbers (got {raw_point!r})."
            )
        clamped_values.append(max(0, min(1000, round(float(coordinate)))))
    return (clamped_values[0], clamped_values[1])


def normalize_box_2d(raw_box: Sequence[int | float]) -> tuple[int, int, int, int]:
    """Validate and clamp a ``[ymin, xmin, ymax, xmax]`` box into ``[0, 1000]``.

    Automatically swaps inverted min/max pairs, rejects booleans or non-finite
    numbers, and enforces a minimum span of 4 normalized units on both axes so
    annotations and screen crops never collapse to zero area.
    """
    if isinstance(raw_box, (str, bytes)) or not isinstance(raw_box, Sequence):
        raise ValueError("box_2d must be a 4-element sequence [ymin, xmin, ymax, xmax].")
    if len(raw_box) != 4:
        raise ValueError(f"box_2d must contain exactly 4 coordinates (got {len(raw_box)}).")

    clamped_values: list[int] = []
    for coordinate in raw_box:
        if (
            isinstance(coordinate, bool)
            or not isinstance(coordinate, (int, float))
            or not math.isfinite(float(coordinate))
        ):
            raise ValueError(
                f"box_2d coordinates must be finite numbers (got {raw_box!r})."
            )
        clamped = max(0, min(1000, round(float(coordinate))))
        clamped_values.append(clamped)

    ymin, xmin, ymax, xmax = clamped_values
    if ymin > ymax:
        ymin, ymax = ymax, ymin
    if xmin > xmax:
        xmin, xmax = xmax, xmin

    if (ymax - ymin) < MIN_BOX_SPAN_UNITS or (xmax - xmin) < MIN_BOX_SPAN_UNITS:
        raise ValueError(
            f"box_2d span must be at least {MIN_BOX_SPAN_UNITS} units per axis "
            f"(got {(ymin, xmin, ymax, xmax)!r})."
        )
    return (ymin, xmin, ymax, xmax)


def validate_inline_image_data_url(value: str | None) -> str | None:
    """Allow only bounded inline base64 image data URLs; strip external URLs."""
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > MAX_INLINE_IMAGE_DATA_URL_CHARS:
        return None
    if not _INLINE_IMAGE_DATA_URL_PATTERN.match(stripped):
        return None
    return stripped


def _truncate_clean(value: str | None, max_length: int) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    if not cleaned:
        return None
    if len(cleaned) <= max_length:
        return cleaned
    return cleaned[: max(1, max_length - 1)].rstrip() + "…"
