"""Smart Overlay schemas, vision helpers, asset resolver, and scene builders.

This package intentionally stays free of FastAPI, Starlette, and Uvicorn
imports and lazy-loads heavy optional modules (``cv2`` / ``numpy`` / ``httpx2``)
via PEP 562 ``__getattr__`` so ``import app.overlay`` stays instant.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.overlay.schemas import (
    MAX_INLINE_IMAGE_DATA_URL_CHARS,
    AffixDiffAction,
    AffixDiffCardPayload,
    AffixDiffRow,
    AssetResolutionSource,
    ComboSequenceCardPayload,
    ComboSequenceStep,
    CountdownTimerEntry,
    CountdownTimersCardPayload,
    CraftingRecipeCardPayload,
    ItemRecommendationCardPayload,
    ItemRecommendationStatus,
    OverlayScenePayload,
    PathInterpolation,
    PathLineStyle,
    RecipeComponentEntry,
    RecommendedItemEntry,
    SemanticAssetCategory,
    SmartVisualCardPayload,
    SpatialAnnotation,
    SpatialAnnotationStyle,
    SpatialAnnotationTone,
    SpatialPathAnnotation,
    SpatialTextOverlay,
    SpatialZoneOverlay,
    TacticalQuickBullet,
    TacticalQuickCardPayload,
    TextOverlayPlacement,
    ThreatPriority,
    ThreatTargetCardPayload,
    ThreatTargetEntry,
    TranslatedTextLine,
    TranslatedTextTone,
    WinConditionCardPayload,
    WinConditionVerdict,
    ZoneOverlayShape,
    normalize_box_2d,
    normalize_point_2d,
    validate_inline_image_data_url,
)

if TYPE_CHECKING:
    from app.overlay.assets import IconAssetResolver, ResolvedAsset
    from app.overlay.scene_builder import (
        build_deterministic_overlay_scene_for_direct_ask,
        compute_expanded_roi_box_2d,
        extract_grounded_boxes_with_engine,
        is_small_spatial_box,
        refine_small_annotations_with_zoom,
        remap_crop_box_to_fullscreen,
    )
    from app.overlay.vision import (
        crop_bgr_box_2d,
        crop_cursor_roi_jpeg,
        encode_annotated_preview_data_url,
        encode_crop_data_url,
    )

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "IconAssetResolver": ("app.overlay.assets", "IconAssetResolver"),
    "ResolvedAsset": ("app.overlay.assets", "ResolvedAsset"),
    "build_deterministic_overlay_scene_for_direct_ask": (
        "app.overlay.scene_builder",
        "build_deterministic_overlay_scene_for_direct_ask",
    ),
    "compute_expanded_roi_box_2d": (
        "app.overlay.scene_builder",
        "compute_expanded_roi_box_2d",
    ),
    "extract_grounded_boxes_with_engine": (
        "app.overlay.scene_builder",
        "extract_grounded_boxes_with_engine",
    ),
    "is_small_spatial_box": (
        "app.overlay.scene_builder",
        "is_small_spatial_box",
    ),
    "refine_small_annotations_with_zoom": (
        "app.overlay.scene_builder",
        "refine_small_annotations_with_zoom",
    ),
    "remap_crop_box_to_fullscreen": (
        "app.overlay.scene_builder",
        "remap_crop_box_to_fullscreen",
    ),
    "crop_bgr_box_2d": ("app.overlay.vision", "crop_bgr_box_2d"),
    "crop_cursor_roi_jpeg": ("app.overlay.vision", "crop_cursor_roi_jpeg"),
    "encode_annotated_preview_data_url": (
        "app.overlay.vision",
        "encode_annotated_preview_data_url",
    ),
    "encode_crop_data_url": ("app.overlay.vision", "encode_crop_data_url"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    module = __import__(module_name, fromlist=[attribute_name])
    value = getattr(module, attribute_name)
    globals()[name] = value
    return value


__all__ = [
    "AffixDiffAction",
    "AffixDiffCardPayload",
    "AffixDiffRow",
    "AssetResolutionSource",
    "ComboSequenceCardPayload",
    "ComboSequenceStep",
    "CountdownTimerEntry",
    "CountdownTimersCardPayload",
    "CraftingRecipeCardPayload",
    "IconAssetResolver",
    "ItemRecommendationCardPayload",
    "ItemRecommendationStatus",
    "MAX_INLINE_IMAGE_DATA_URL_CHARS",
    "OverlayScenePayload",
    "PathInterpolation",
    "PathLineStyle",
    "RecipeComponentEntry",
    "RecommendedItemEntry",
    "SemanticAssetCategory",
    "SmartVisualCardPayload",
    "SpatialAnnotation",
    "SpatialAnnotationStyle",
    "SpatialAnnotationTone",
    "SpatialPathAnnotation",
    "SpatialTextOverlay",
    "SpatialZoneOverlay",
    "TacticalQuickBullet",
    "TacticalQuickCardPayload",
    "TextOverlayPlacement",
    "ThreatPriority",
    "ThreatTargetCardPayload",
    "ThreatTargetEntry",
    "TranslatedTextLine",
    "TranslatedTextTone",
    "WinConditionCardPayload",
    "WinConditionVerdict",
    "ZoneOverlayShape",
    "build_deterministic_overlay_scene_for_direct_ask",
    "crop_bgr_box_2d",
    "crop_cursor_roi_jpeg",
    "encode_annotated_preview_data_url",
    "encode_crop_data_url",
    "extract_grounded_boxes_with_engine",
    "normalize_box_2d",
    "normalize_point_2d",
    "validate_inline_image_data_url",
]
