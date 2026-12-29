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
    GuidedOverlayPlaybook,
    GuidedPlaybookStepSpec,
    ItemRecommendationCardPayload,
    ItemRecommendationStatus,
    OverlayPersistencePolicy,
    OverlayPlaybookStepProgress,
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
    infer_overlay_persistence_policy,
    normalize_box_2d,
    normalize_point_2d,
    validate_inline_image_data_url,
)

if TYPE_CHECKING:
    from app.overlay.assets import IconAssetResolver, ResolvedAsset
    from app.overlay.cursor_tracker import (
        CursorDwellTarget,
        CursorGestureKind,
        CursorGestureSummary,
        CursorProviderCallable,
        CursorSample,
        PttCursorSampler,
        SmartCursorCaptureBundle,
        analyze_cursor_trajectory,
        build_smart_cursor_bundle,
        query_game_window_cursor_normalized,
    )
    from app.overlay.director import OverlayDirector
    from app.overlay.scene_builder import (
        build_deterministic_overlay_scene_for_direct_ask,
        compute_expanded_roi_box_2d,
        extract_grounded_boxes_with_engine,
        is_small_spatial_box,
        refine_small_annotations_with_zoom,
        remap_crop_box_to_fullscreen,
        remap_crop_point_to_fullscreen,
        resolve_and_refine_paths_with_zoom,
    )
    from app.overlay.vision import (
        crop_bgr_box_2d,
        crop_cursor_roi_jpeg,
        encode_annotated_preview_data_url,
        encode_crop_data_url,
        render_overlay_reference_jpeg,
    )

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "IconAssetResolver": ("app.overlay.assets", "IconAssetResolver"),
    "ResolvedAsset": ("app.overlay.assets", "ResolvedAsset"),
    "CursorDwellTarget": ("app.overlay.cursor_tracker", "CursorDwellTarget"),
    "CursorGestureKind": ("app.overlay.cursor_tracker", "CursorGestureKind"),
    "CursorGestureSummary": ("app.overlay.cursor_tracker", "CursorGestureSummary"),
    "CursorProviderCallable": ("app.overlay.cursor_tracker", "CursorProviderCallable"),
    "CursorSample": ("app.overlay.cursor_tracker", "CursorSample"),
    "PttCursorSampler": ("app.overlay.cursor_tracker", "PttCursorSampler"),
    "SmartCursorCaptureBundle": ("app.overlay.cursor_tracker", "SmartCursorCaptureBundle"),
    "analyze_cursor_trajectory": ("app.overlay.cursor_tracker", "analyze_cursor_trajectory"),
    "build_smart_cursor_bundle": ("app.overlay.cursor_tracker", "build_smart_cursor_bundle"),
    "query_game_window_cursor_normalized": (
        "app.overlay.cursor_tracker",
        "query_game_window_cursor_normalized",
    ),
    "OverlayDirector": ("app.overlay.director", "OverlayDirector"),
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
    "remap_crop_point_to_fullscreen": (
        "app.overlay.scene_builder",
        "remap_crop_point_to_fullscreen",
    ),
    "resolve_and_refine_paths_with_zoom": (
        "app.overlay.scene_builder",
        "resolve_and_refine_paths_with_zoom",
    ),
    "crop_bgr_box_2d": ("app.overlay.vision", "crop_bgr_box_2d"),
    "crop_cursor_roi_jpeg": ("app.overlay.vision", "crop_cursor_roi_jpeg"),
    "encode_annotated_preview_data_url": (
        "app.overlay.vision",
        "encode_annotated_preview_data_url",
    ),
    "encode_crop_data_url": ("app.overlay.vision", "encode_crop_data_url"),
    "render_overlay_reference_jpeg": (
        "app.overlay.vision",
        "render_overlay_reference_jpeg",
    ),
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
    "CursorDwellTarget",
    "CursorGestureKind",
    "CursorGestureSummary",
    "CursorProviderCallable",
    "CursorSample",
    "GuidedOverlayPlaybook",
    "GuidedPlaybookStepSpec",
    "IconAssetResolver",
    "ItemRecommendationCardPayload",
    "ItemRecommendationStatus",
    "MAX_INLINE_IMAGE_DATA_URL_CHARS",
    "OverlayDirector",
    "OverlayPersistencePolicy",
    "OverlayPlaybookStepProgress",
    "OverlayScenePayload",
    "PathInterpolation",
    "PathLineStyle",
    "PttCursorSampler",
    "RecipeComponentEntry",
    "RecommendedItemEntry",
    "SemanticAssetCategory",
    "SmartCursorCaptureBundle",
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
    "analyze_cursor_trajectory",
    "build_deterministic_overlay_scene_for_direct_ask",
    "build_smart_cursor_bundle",
    "crop_bgr_box_2d",
    "crop_cursor_roi_jpeg",
    "encode_annotated_preview_data_url",
    "encode_crop_data_url",
    "extract_grounded_boxes_with_engine",
    "infer_overlay_persistence_policy",
    "normalize_box_2d",
    "normalize_point_2d",
    "query_game_window_cursor_normalized",
    "remap_crop_point_to_fullscreen",
    "render_overlay_reference_jpeg",
    "resolve_and_refine_paths_with_zoom",
    "validate_inline_image_data_url",
]
