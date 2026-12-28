"""Spatial ``box_2d`` grounding and zero-LLM direct-ask card builders."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.config import AppLanguage
from app.engines.base import (
    Engine,
    EngineRequest,
    StructuredJsonCapable,
    Tier,
    collect_stream,
)
from app.overlay.assets import (
    DOTA2_CANONICAL_ITEM_LABELS,
    DOTA2_ITEM_SLUG_ALIASES,
    IconAssetResolver,
)
from app.overlay.schemas import (
    ItemRecommendationCardPayload,
    OverlayScenePayload,
    RecommendedItemEntry,
    SpatialAnnotation,
    normalize_box_2d,
)

NormalizedBox2DTuple = tuple[int, int, int, int]
from app.overlay.vision import crop_bgr_box_2d
from app.state import slugify_game_name

_ITEM_QUESTION_PATTERN = re.compile(
    r"(买|出|装|升级|合成|下件|什么|item|buy|build|upgrade|next)",
    re.IGNORECASE,
)


def _strip_markdown_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def is_small_spatial_box(
    box_2d: tuple[int, int, int, int] | Sequence[int],
    *,
    threshold_units: int = 130,
) -> bool:
    """Return ``True`` when a normalized box is small enough to benefit from zoom refinement."""
    ymin, xmin, ymax, xmax = normalize_box_2d(box_2d)
    return (ymax - ymin) <= threshold_units or (xmax - xmin) <= threshold_units


def compute_expanded_roi_box_2d(
    box_2d: tuple[int, int, int, int] | Sequence[int],
    *,
    margin_units: int = 150,
    min_span_units: int = 280,
) -> NormalizedBox2DTuple:
    """Expand a coarse ``[0..1000]`` box with context margin for Stage-2 zoom cropping.

    Guarantees adjacent tiles (e.g. lookalike hero portraits next to the coarse
    guess) stay inside the crop while clamping cleanly inside ``[0, 1000]``.
    """
    ymin, xmin, ymax, xmax = normalize_box_2d(box_2d)
    clamped_margin = max(0, int(margin_units))
    target_min_span = max(10, min(1000, int(min_span_units)))

    def _expand_axis(low: int, high: int) -> tuple[int, int]:
        expanded_low = max(0, low - clamped_margin)
        expanded_high = min(1000, high + clamped_margin)
        current_span = expanded_high - expanded_low
        if current_span < target_min_span:
            deficit = target_min_span - current_span
            grow_low = deficit // 2
            grow_high = deficit - grow_low
            expanded_low = max(0, expanded_low - grow_low)
            expanded_high = min(1000, expanded_high + grow_high)
            remaining = target_min_span - (expanded_high - expanded_low)
            if remaining > 0:
                if expanded_low == 0:
                    expanded_high = min(1000, expanded_high + remaining)
                else:
                    expanded_low = max(0, expanded_low - remaining)
        if expanded_high <= expanded_low:
            expanded_high = min(1000, expanded_low + 1)
        return expanded_low, expanded_high

    roi_ymin, roi_ymax = _expand_axis(ymin, ymax)
    roi_xmin, roi_xmax = _expand_axis(xmin, xmax)
    return normalize_box_2d((roi_ymin, roi_xmin, roi_ymax, roi_xmax))


def remap_crop_box_to_fullscreen(
    roi_box_2d: tuple[int, int, int, int] | Sequence[int],
    local_box_2d: tuple[int, int, int, int] | Sequence[int],
) -> NormalizedBox2DTuple:
    """Map crop-local ``[0..1000]`` coordinates back to full-screen ``[0..1000]`` space."""
    roi_ymin, roi_xmin, roi_ymax, roi_xmax = normalize_box_2d(roi_box_2d)
    local_ymin, local_xmin, local_ymax, local_xmax = normalize_box_2d(local_box_2d)
    roi_height = roi_ymax - roi_ymin
    roi_width = roi_xmax - roi_xmin

    mapped_ymin = round(roi_ymin + (local_ymin / 1000.0) * roi_height)
    mapped_xmin = round(roi_xmin + (local_xmin / 1000.0) * roi_width)
    mapped_ymax = round(roi_ymin + (local_ymax / 1000.0) * roi_height)
    mapped_xmax = round(roi_xmin + (local_xmax / 1000.0) * roi_width)

    clamped_ymin = max(0, min(999, mapped_ymin))
    clamped_xmin = max(0, min(999, mapped_xmin))
    clamped_ymax = max(clamped_ymin + 1, min(1000, mapped_ymax))
    clamped_xmax = max(clamped_xmin + 1, min(1000, mapped_xmax))
    return normalize_box_2d((clamped_ymin, clamped_xmin, clamped_ymax, clamped_xmax))


async def _invoke_json_or_stream(
    model_engine: Engine,
    request: EngineRequest,
) -> str:
    if isinstance(model_engine, StructuredJsonCapable):
        reply = await model_engine.generate_json(request)
    else:
        reply = await collect_stream(model_engine.stream(request))
    return reply.text


def _can_zoom_refine_image(image_bgr: Any) -> bool:
    if image_bgr is None or not hasattr(image_bgr, "shape"):
        return False
    if len(image_bgr.shape) < 2:
        return False
    height, width = int(image_bgr.shape[0]), int(image_bgr.shape[1])
    return height >= 64 and width >= 64


async def _zoom_refine_single_box(
    image_bgr: Any,
    *,
    target_name: str,
    coarse_box_2d: tuple[int, int, int, int],
    model_engine: Engine,
    language: AppLanguage,
    grounding_tier: Tier,
    excluded_boxes: Sequence[tuple[str, tuple[int, int, int, int]]] = (),
) -> tuple[NormalizedBox2DTuple | None, str | None, bool]:
    """Run Stage-2 zoomed ROI refinement on a small coarse box.

    Returns ``(remapped_box_2d_or_None, optional_label, explicitly_not_found)``.
    When parsing fails (e.g. generic fallback text), returns ``(None, None, False)``
    so the caller safely retains the Stage-1 coarse box.
    """
    from app.encode import encode_jpeg

    roi_box_2d = compute_expanded_roi_box_2d(coarse_box_2d)
    roi_bgr = crop_bgr_box_2d(image_bgr, roi_box_2d, padding_ratio=0.0)
    if roi_bgr is None or not hasattr(roi_bgr, "shape"):
        return None, None, False

    zoomed_jpeg_bytes = encode_jpeg(roi_bgr, max_side=1280, quality=90)
    excluded_note = ""
    if excluded_boxes:
        excluded_lines = [
            f"- {label}: fullscreen box_2d={list(box)}"
            for label, box in excluded_boxes
        ]
        if language == "en":
            excluded_note = (
                "\nPreviously rejected wrong positions (DO NOT pick them again):\n"
                + "\n".join(excluded_lines)
            )
        else:
            excluded_note = (
                "\n此前被玩家否定的错误位置（请务必避开这些格子）：\n"
                + "\n".join(excluded_lines)
            )

    if language == "en":
        instructions = (
            "You are a precision UI/hero-portrait localizer inspecting a zoomed-in crop of a game screenshot. "
            "Carefully distinguish lookalike adjacent portraits or icons (check exact face, weapon, color, silhouette, and alphabetical grid order). "
            "Return strict JSON only: {\"found\": true, \"box_2d\": [ymin, xmin, ymax, xmax], \"label\": \"short name\"} "
            "with coordinates in 0..1000 relative to THIS cropped image, or {\"found\": false} if the target is not visible inside this crop."
        )
        prompt = (
            f"Find the exact tile/icon for \"{target_name}\" inside this zoomed crop."
            f"{excluded_note}"
        )
    else:
        instructions = (
            "你是高精度游戏图标/英雄头像定位器，正在查看游戏截图的局部放大裁剪图。"
            "请仔细辨认相邻相似的英雄头像或装备图标（核对脸部特征、武器轮廓、色调及网格排列顺序），严防串格。"
            "只返回严格 JSON：{\"found\": true, \"box_2d\": [ymin, xmin, ymax, xmax], \"label\": \"18字内短标签\"}"
            "（坐标为相对**本张放大裁剪图**的 0..1000 整数）；如果目标确实不在这张裁剪图里，返回 {\"found\": false}。"
        )
        prompt = (
            f"请在这张局部放大图中精确框出目标「{target_name}」。"
            f"{excluded_note}"
        )

    refine_request = EngineRequest(
        instructions=instructions,
        text=prompt,
        images=[zoomed_jpeg_bytes],
        mime_type="image/jpeg",
        tier=grounding_tier,
    )
    raw_reply_text = await _invoke_json_or_stream(model_engine, refine_request)
    try:
        parsed = json.loads(_strip_markdown_fences(raw_reply_text))
    except json.JSONDecodeError:
        return None, None, False

    if not isinstance(parsed, dict) or "found" not in parsed:
        return None, None, False
    if parsed.get("found") is False:
        return None, None, True
    if parsed.get("found") is not True:
        return None, None, False

    raw_local_box = parsed.get("box_2d")
    try:
        remapped_box = remap_crop_box_to_fullscreen(roi_box_2d, raw_local_box)
    except ValueError:
        return None, None, False
    raw_label = str(parsed.get("label") or "").strip()
    return remapped_box, (raw_label if raw_label else None), False


async def refine_small_annotations_with_zoom(
    image_bgr: Any,
    raw_annotations: Sequence[Mapping[str, Any]],
    *,
    model_engine: Engine,
    language: AppLanguage = "zh-CN",
    grounding_tier: Tier = "strong",
    excluded_boxes: Sequence[tuple[str, tuple[int, int, int, int]]] = (),
) -> list[dict[str, Any]]:
    """Refine small agent-supplied ``annotations`` via Stage-2 ROI zoom cropping."""
    if not raw_annotations or not _can_zoom_refine_image(image_bgr):
        return [dict(item) for item in raw_annotations]

    refined_list: list[dict[str, Any]] = []
    for raw_entry in raw_annotations:
        entry_copy = dict(raw_entry)
        try:
            coarse_box = normalize_box_2d(entry_copy.get("box_2d"))
        except ValueError:
            refined_list.append(entry_copy)
            continue

        if not is_small_spatial_box(coarse_box):
            refined_list.append(entry_copy)
            continue

        target_name = str(entry_copy.get("label") or "").strip()
        if not target_name:
            refined_list.append(entry_copy)
            continue

        remapped_box, refined_label, _ = await _zoom_refine_single_box(
            image_bgr,
            target_name=target_name,
            coarse_box_2d=coarse_box,
            model_engine=model_engine,
            language=language,
            grounding_tier=grounding_tier,
            excluded_boxes=excluded_boxes,
        )
        if remapped_box is not None:
            entry_copy["box_2d"] = list(remapped_box)
            if refined_label:
                entry_copy["label"] = refined_label
        refined_list.append(entry_copy)
    return refined_list


async def extract_grounded_boxes_with_engine(
    image_bgr: Any,
    targets: Sequence[str],
    *,
    model_engine: Engine,
    language: AppLanguage = "zh-CN",
    grounding_tier: Tier = "medium",
    enable_zoom_refinement: bool = True,
    excluded_boxes: Sequence[tuple[str, tuple[int, int, int, int]]] = (),
    on_zoom_refine: Any | None = None,
) -> list[SpatialAnnotation]:
    """Locate requested UI/item/hero targets with optional 2-stage zoom refinement."""
    cleaned_targets = [
        str(target).strip() for target in targets if str(target).strip()
    ][:4]
    if image_bgr is None or not cleaned_targets:
        return []

    from app.encode import encode_jpeg

    jpeg_bytes = encode_jpeg(image_bgr, max_side=1920, quality=88)
    target_list_text = ", ".join(f'"{name}"' for name in cleaned_targets)
    excluded_note = ""
    if excluded_boxes:
        excluded_lines = [
            f"- {label}: box_2d={list(box)}" for label, box in excluded_boxes
        ]
        if language == "en":
            excluded_note = (
                "\nPreviously rejected wrong positions (do NOT repeat them):\n"
                + "\n".join(excluded_lines)
            )
        else:
            excluded_note = (
                "\n此前被否定的错误坐标（严禁重复框选）：\n"
                + "\n".join(excluded_lines)
            )

    if language == "en":
        instructions = (
            "Locate the requested visible game UI elements, hero portraits, or items in this screenshot. "
            "Return strict JSON with key 'annotations': array of objects containing "
            "'target' (string), 'label' (<=18 chars), 'box_2d' ([ymin, xmin, ymax, xmax] ints in 0..1000), "
            "'style' ('pointer_arrow' or 'pulse_ring'), and 'tone' ('recommend' or 'info'). "
            "Omit targets that are not clearly visible."
        )
        prompt = f"Locate these targets on screen: {target_list_text}{excluded_note}"
    else:
        instructions = (
            "请在当前游戏截图中定位指定可见界面元素、英雄头像或装备位置。"
            "严格返回 JSON，顶层键为 'annotations'，数组元素包含："
            "'target'、'label'（18字内短标签）、'box_2d'（[ymin, xmin, ymax, xmax]，0到1000整数）、"
            "'style'（'pointer_arrow' 或 'pulse_ring'）、'tone'（'recommend' 或 'info'）。"
            "看不清的目标直接跳过，禁止编造坐标。"
        )
        prompt = f"请在画面中定位这些目标：{target_list_text}{excluded_note}"

    request = EngineRequest(
        instructions=instructions,
        text=prompt,
        images=[jpeg_bytes],
        mime_type="image/jpeg",
        tier=grounding_tier,
    )
    raw_stage1_text = await _invoke_json_or_stream(model_engine, request)
    try:
        parsed = json.loads(_strip_markdown_fences(raw_stage1_text))
    except json.JSONDecodeError:
        return []

    raw_annotations = parsed.get("annotations") if isinstance(parsed, dict) else None
    if not isinstance(raw_annotations, list):
        return []

    can_zoom_refine = enable_zoom_refinement and _can_zoom_refine_image(image_bgr)
    annotations: list[SpatialAnnotation] = []
    for index, raw_entry in enumerate(raw_annotations[:4], start=1):
        if not isinstance(raw_entry, dict):
            continue
        raw_box = raw_entry.get("box_2d")
        target_hint = str(raw_entry.get("target") or "").strip()
        raw_label = str(
            raw_entry.get("label") or target_hint or f"Target {index}"
        ).strip()
        try:
            coarse_box = normalize_box_2d(raw_box)
        except ValueError:
            continue

        resolved_box = coarse_box
        resolved_label = raw_label
        if can_zoom_refine and is_small_spatial_box(coarse_box):
            if callable(on_zoom_refine):
                on_zoom_refine(target_hint or raw_label)
            remapped_box, refined_label, _ = await _zoom_refine_single_box(
                image_bgr,
                target_name=target_hint or raw_label,
                coarse_box_2d=coarse_box,
                model_engine=model_engine,
                language=language,
                grounding_tier=grounding_tier,
                excluded_boxes=excluded_boxes,
            )
            if remapped_box is not None:
                resolved_box = remapped_box
                if refined_label:
                    resolved_label = refined_label

        style_value = str(raw_entry.get("style") or "pointer_arrow")
        if style_value not in ("pulse_ring", "pointer_arrow", "avoid_cross"):
            style_value = "pointer_arrow"
        tone_value = str(raw_entry.get("tone") or "recommend")
        if tone_value not in ("recommend", "warning", "info"):
            tone_value = "recommend"
        try:
            annotations.append(
                SpatialAnnotation(
                    annotation_id=f"locate-{index}",
                    box_2d=resolved_box,
                    label=resolved_label,
                    style=style_value,  # type: ignore[arg-type]
                    tone=tone_value,  # type: ignore[arg-type]
                    step_number=index,
                )
            )
        except ValueError:
            continue
    return annotations


def _match_dota2_items_in_text(reply_text: str, *, max_items: int = 3) -> list[str]:
    lowered = reply_text.lower()
    matched_with_positions: list[tuple[int, str]] = []
    seen_slugs: set[str] = set()

    # Check longer aliases first to prefer specific names (e.g. 大推推 over 推推).
    sorted_aliases = sorted(
        DOTA2_ITEM_SLUG_ALIASES.items(),
        key=lambda pair: len(pair[0]),
        reverse=True,
    )
    for alias, slug in sorted_aliases:
        if slug in seen_slugs or len(alias) < 2:
            continue
        # For ASCII abbreviations like "bkb" / "mkb" / "sny", enforce word boundaries.
        if alias.isascii():
            match = re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", lowered)
            position = match.start() if match else -1
        else:
            position = lowered.find(alias)
        if position >= 0:
            seen_slugs.add(slug)
            matched_with_positions.append((position, slug))

    matched_with_positions.sort(key=lambda pair: pair[0])
    return [slug for _, slug in matched_with_positions[:max_items]]


async def build_deterministic_overlay_scene_for_direct_ask(
    *,
    reply_id: int,
    question_id: int | None,
    game_slug: str | None,
    question_text: str,
    reply_text: str,
    resolver: IconAssetResolver,
    language: AppLanguage = "zh-CN",
    allow_network: bool = False,
) -> OverlayScenePayload | None:
    """Build an instant catalog item card for direct in-game asks with ZERO LLM calls.

    Guarantees low-latency direct ``ask()`` never triggers extra model turns or
    delays streaming TTS playback.
    """
    if not question_text.strip() or not reply_text.strip():
        return None
    if not _ITEM_QUESTION_PATTERN.search(question_text):
        return None

    normalized_slug = slugify_game_name(game_slug or "default")
    if normalized_slug not in ("dota-2", "dota2"):
        return None

    matched_slugs = _match_dota2_items_in_text(reply_text, max_items=3)
    if not matched_slugs:
        return None

    entries: list[RecommendedItemEntry] = []
    for index, slug in enumerate(matched_slugs):
        zh_name, en_name, category = DOTA2_CANONICAL_ITEM_LABELS.get(
            slug,
            (slug.replace("_", " ").title(), slug.replace("_", " ").title(), "utility"),
        )
        display_name = en_name if language == "en" else zh_name
        subtitle = zh_name if language == "en" else en_name
        entries.append(
            RecommendedItemEntry(
                name=display_name,
                subtitle=subtitle,
                category=category,
                status="buy_now" if index == 0 else "next",
            )
        )

    scene = OverlayScenePayload(
        reply_id=reply_id,
        question_id=question_id,
        game_slug=normalized_slug,
        card=ItemRecommendationCardPayload(
            title="Item Recommendation" if language == "en" else "装备建议",
            items=tuple(entries),
            source_label="Dota 2 Catalog" if language == "en" else "Dota 2 装备库",
        ),
    )
    return await resolver.hydrate_overlay_scene(
        scene,
        game_slug=normalized_slug,
        allow_network=allow_network,
    )


__all__ = [
    "build_deterministic_overlay_scene_for_direct_ask",
    "compute_expanded_roi_box_2d",
    "extract_grounded_boxes_with_engine",
    "is_small_spatial_box",
    "refine_small_annotations_with_zoom",
    "remap_crop_box_to_fullscreen",
]
