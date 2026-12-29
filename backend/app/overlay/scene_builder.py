"""Spatial ``box_2d`` grounding and zero-LLM direct-ask card builders."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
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
    normalize_point_2d,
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
    threshold_units: int = 85,
    max_area_units: int = 5500,
) -> bool:
    """Return ``True`` when a normalized box is small enough to benefit from zoom refinement."""
    ymin, xmin, ymax, xmax = normalize_box_2d(box_2d)
    height_units = ymax - ymin
    width_units = xmax - xmin
    return (
        height_units <= threshold_units and width_units <= threshold_units
    ) or (height_units * width_units <= max_area_units)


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


def remap_crop_point_to_fullscreen(
    roi_box_2d: tuple[int, int, int, int] | Sequence[int],
    local_point_yx: tuple[int, int] | Sequence[int | float],
) -> tuple[int, int]:
    """Map crop-local ``[0..1000]`` ``[y, x]`` back to full-screen ``[0..1000]`` space."""
    roi_ymin, roi_xmin, roi_ymax, roi_xmax = normalize_box_2d(roi_box_2d)
    local_y, local_x = normalize_point_2d(local_point_yx)
    mapped_y = round(roi_ymin + (local_y / 1000.0) * (roi_ymax - roi_ymin))
    mapped_x = round(roi_xmin + (local_x / 1000.0) * (roi_xmax - roi_xmin))
    return (max(0, min(1000, mapped_y)), max(0, min(1000, mapped_x)))


def _project_fullscreen_point_to_crop(
    roi_box_2d: tuple[int, int, int, int],
    fullscreen_point_yx: tuple[int, int],
) -> tuple[int, int]:
    roi_ymin, roi_xmin, roi_ymax, roi_xmax = roi_box_2d
    roi_height = max(1, roi_ymax - roi_ymin)
    roi_width = max(1, roi_xmax - roi_xmin)
    local_y = round(((fullscreen_point_yx[0] - roi_ymin) / roi_height) * 1000.0)
    local_x = round(((fullscreen_point_yx[1] - roi_xmin) / roi_width) * 1000.0)
    return (max(0, min(1000, local_y)), max(0, min(1000, local_x)))


async def _locate_region_box_with_engine(
    image_bgr: Any,
    *,
    region_description: str,
    model_engine: Engine,
    language: AppLanguage,
) -> NormalizedBox2DTuple | None:
    from app.encode import encode_jpeg

    jpeg_bytes = encode_jpeg(image_bgr, max_side=1920, quality=86)
    if language == "en":
        instructions = (
            "Locate the requested map/panel/UI region in this game screenshot. "
            "Return strict JSON only: {\"found\": true, \"box_2d\": [ymin, xmin, ymax, xmax]} "
            "with integer coordinates in 0..1000, or {\"found\": false}."
        )
        prompt = f"Locate the bounding box for: {region_description}"
    else:
        instructions = (
            "请在当前游戏截图中框出指定的地图/小地图/雷达或界面面板区域。"
            "只返回严格 JSON：{\"found\": true, \"box_2d\": [ymin, xmin, ymax, xmax]}"
            "（0..1000 整数坐标）；如果画面里没有该区域，返回 {\"found\": false}。"
        )
        prompt = f"请框出该区域的边界：{region_description}"

    request = EngineRequest(
        instructions=instructions,
        text=prompt,
        images=[jpeg_bytes],
        mime_type="image/jpeg",
        tier="fast",
        prefer_minimal_thinking=True,
    )
    raw_text = await _invoke_json_or_stream(model_engine, request)
    try:
        parsed = json.loads(_strip_markdown_fences(raw_text))
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or parsed.get("found") is not True:
        return None
    try:
        return normalize_box_2d(parsed.get("box_2d"))
    except ValueError:
        return None


def _extract_valid_points_list(raw_points: Any) -> list[tuple[int, int]]:
    if not isinstance(raw_points, Sequence) or isinstance(raw_points, (str, bytes)):
        return []
    valid_points: list[tuple[int, int]] = []
    for raw_point in raw_points[:10]:
        try:
            valid_points.append(normalize_point_2d(raw_point))
        except ValueError:
            continue
    return valid_points


def _collect_previous_local_path_note(
    previous_paths: Sequence[Mapping[str, Any]],
    *,
    roi_box_2d: tuple[int, int, int, int],
    language: AppLanguage,
) -> str:
    if not previous_paths:
        return ""
    lines: list[str] = []
    for previous_entry in previous_paths[:2]:
        prev_label = str(previous_entry.get("label") or "route").strip()
        prev_points = _extract_valid_points_list(previous_entry.get("points"))
        if len(prev_points) < 2:
            continue
        local_points = [
            list(_project_fullscreen_point_to_crop(roi_box_2d, point))
            for point in prev_points
        ]
        lines.append(f"- {prev_label}: {local_points}")
    if not lines:
        return ""
    if language == "en":
        return (
            "\nPrevious route points in THIS cropped image's 0..1000 space:\n"
            + "\n".join(lines)
        )
    return (
        "\n上一轮在这张局部放大图（0..1000 坐标系）里画的坐标：\n"
        + "\n".join(lines)
    )


async def resolve_and_refine_paths_with_zoom(
    image_bgr: Any,
    raw_paths: Sequence[Mapping[str, Any]],
    *,
    model_engine: Engine | None,
    language: AppLanguage = "zh-CN",
    grounding_tier: Tier = "medium",
    previous_paths: Sequence[Mapping[str, Any]] = (),
    user_correction_hint: str = "",
    on_zoom_refine: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """Ground or refine ``paths`` inside a zoomed local ROI crop (5-7x precision on minimaps)."""
    if not raw_paths:
        return []

    can_zoom = model_engine is not None and _can_zoom_refine_image(image_bgr)
    resolved_paths: list[dict[str, Any]] = []
    for raw_entry in raw_paths[:4]:
        if not isinstance(raw_entry, Mapping):
            continue
        clean_entry = {
            key: value
            for key, value in raw_entry.items()
            if key not in ("region_hint", "waypoint_targets")
        }
        region_hint = str(raw_entry.get("region_hint") or "").strip()
        raw_waypoints = raw_entry.get("waypoint_targets")
        waypoint_targets = (
            [str(item).strip() for item in raw_waypoints if str(item).strip()][:8]
            if isinstance(raw_waypoints, Sequence)
            and not isinstance(raw_waypoints, (str, bytes))
            else []
        )
        valid_points = _extract_valid_points_list(raw_entry.get("points"))
        label = str(raw_entry.get("label") or "").strip()

        if not can_zoom:
            if len(valid_points) >= 2:
                clean_entry["points"] = [list(point) for point in valid_points]
                resolved_paths.append(clean_entry)
            continue

        has_compact_points = False
        points_bounds: tuple[int, int, int, int] | None = None
        if len(valid_points) >= 2:
            min_y = min(point[0] for point in valid_points)
            max_y = max(point[0] for point in valid_points)
            min_x = min(point[1] for point in valid_points)
            max_x = max(point[1] for point in valid_points)
            points_bounds = (min_y, min_x, max_y, max_x)
            has_compact_points = (max_y - min_y) <= 320 and (max_x - min_x) <= 320

        should_run_zoom = (
            len(waypoint_targets) >= 2
            or bool(region_hint)
            or len(valid_points) < 2
            or (has_compact_points and (bool(label) or bool(user_correction_hint.strip())))
        )
        if not should_run_zoom:
            clean_entry["points"] = [list(point) for point in valid_points]
            resolved_paths.append(clean_entry)
            continue

        assert model_engine is not None
        roi_box_2d: NormalizedBox2DTuple | None = None
        if (
            points_bounds is not None
            and (points_bounds[2] - points_bounds[0]) <= 360
            and (points_bounds[3] - points_bounds[1]) <= 360
            and not region_hint
        ):
            roi_box_2d = compute_expanded_roi_box_2d(
                points_bounds,
                margin_units=135,
                min_span_units=260,
            )
        else:
            search_region = region_hint or (
                f"containing {label or ', '.join(waypoint_targets[:3])}"
                if language == "en"
                else f"包含「{label or '、'.join(waypoint_targets[:3])}」的小地图或局部地图区域"
            )
            located_box = await _locate_region_box_with_engine(
                image_bgr,
                region_description=search_region,
                model_engine=model_engine,
                language=language,
            )
            if located_box is not None:
                roi_box_2d = compute_expanded_roi_box_2d(
                    located_box,
                    margin_units=45,
                    min_span_units=240,
                )
            elif points_bounds is not None:
                roi_box_2d = compute_expanded_roi_box_2d(
                    points_bounds,
                    margin_units=135,
                    min_span_units=260,
                )

        if roi_box_2d is None:
            if len(valid_points) >= 2:
                clean_entry["points"] = [list(point) for point in valid_points]
                resolved_paths.append(clean_entry)
            continue

        if callable(on_zoom_refine):
            on_zoom_refine(region_hint or label or "route")

        roi_bgr = crop_bgr_box_2d(image_bgr, roi_box_2d, padding_ratio=0.0)
        if roi_bgr is None or not hasattr(roi_bgr, "shape"):
            if len(valid_points) >= 2:
                clean_entry["points"] = [list(point) for point in valid_points]
                resolved_paths.append(clean_entry)
            continue

        from app.encode import encode_jpeg

        crop_height, crop_width = int(roi_bgr.shape[0]), int(roi_bgr.shape[1])
        longest_side = max(crop_height, crop_width)
        prepared_bgr = roi_bgr
        if 0 < longest_side < 768:
            import cv2

            scale = 768.0 / float(longest_side)
            prepared_bgr = cv2.resize(
                roi_bgr,
                (max(1, round(crop_width * scale)), max(1, round(crop_height * scale))),
                interpolation=cv2.INTER_CUBIC,
            )
        zoomed_jpeg_bytes = encode_jpeg(prepared_bgr, max_side=1024, quality=92)

        previous_note = (
            _collect_previous_local_path_note(
                previous_paths,
                roi_box_2d=roi_box_2d,
                language=language,
            )
            if user_correction_hint.strip()
            else ""
        )
        correction_note = ""
        if user_correction_hint.strip():
            correction_note = (
                f"\nPlayer correction: {user_correction_hint.strip()}"
                if language == "en"
                else f"\n玩家纠错反馈：{user_correction_hint.strip()}（请精准修正偏离或未到达目标中心的航点）"
            )

        waypoints_text = (
            " -> ".join(waypoint_targets)
            if waypoint_targets
            else (label or ("requested route" if language == "en" else "目标路线"))
        )
        if language == "en":
            instructions = (
                "You are a precision minimap/map route waypoint localizer inspecting a zoomed-in crop. "
                "Place each waypoint squarely on the exact center of the requested tower, pit, camp, or landmark icon visible in THIS crop. "
                "Return strict JSON only: {\"found\": true, \"points\": [[y1, x1], [y2, x2], ...]} "
                "with 2..10 integer [y, x] points in 0..1000 relative to THIS cropped image, or {\"found\": false}."
            )
            prompt = (
                f"Plot ordered route waypoints in this zoomed map crop: {waypoints_text}."
                f"{previous_note}{correction_note}"
            )
        else:
            instructions = (
                "你是高精度小地图/局部地图航点定位器，正在查看放大裁剪后的高清地图区域。"
                "请把每个航点精确落在**本张放大裁剪图**里对应防御塔、肉山坑、野区或地标图标的中心。"
                "只返回严格 JSON：{\"found\": true, \"points\": [[y1, x1], [y2, x2], ...]}"
                "（2..10 个相对**本张放大裁剪图**的 0..1000 整数 [y, x] 坐标）；如果完全看不到目标区域，返回 {\"found\": false}。"
            )
            prompt = (
                f"请在这张放大地图中按顺序标出路线航点：{waypoints_text}。"
                f"{previous_note}{correction_note}"
            )

        stage2_request = EngineRequest(
            instructions=instructions,
            text=prompt,
            images=[zoomed_jpeg_bytes],
            mime_type="image/jpeg",
            tier=grounding_tier,
            prefer_minimal_thinking=True,
        )
        raw_stage2_text = await _invoke_json_or_stream(model_engine, stage2_request)
        remapped_points: list[tuple[int, int]] = []
        try:
            parsed_stage2 = json.loads(_strip_markdown_fences(raw_stage2_text))
        except json.JSONDecodeError:
            parsed_stage2 = None
        if isinstance(parsed_stage2, dict) and parsed_stage2.get("found") is True:
            local_points = _extract_valid_points_list(parsed_stage2.get("points"))
            remapped_points = [
                remap_crop_point_to_fullscreen(roi_box_2d, point)
                for point in local_points
            ]

        if len(remapped_points) >= 2:
            clean_entry["points"] = [list(point) for point in remapped_points]
            resolved_paths.append(clean_entry)
        elif len(valid_points) >= 2:
            clean_entry["points"] = [list(point) for point in valid_points]
            resolved_paths.append(clean_entry)
    return resolved_paths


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
        prefer_minimal_thinking=True,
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

        remapped_box, refined_label, explicitly_not_found = await _zoom_refine_single_box(
            image_bgr,
            target_name=target_name,
            coarse_box_2d=coarse_box,
            model_engine=model_engine,
            language=language,
            grounding_tier=grounding_tier,
            excluded_boxes=excluded_boxes,
        )
        if explicitly_not_found:
            continue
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
        prefer_minimal_thinking=True,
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
            remapped_box, refined_label, explicitly_not_found = await _zoom_refine_single_box(
                image_bgr,
                target_name=target_hint or raw_label,
                coarse_box_2d=coarse_box,
                model_engine=model_engine,
                language=language,
                grounding_tier=grounding_tier,
                excluded_boxes=excluded_boxes,
            )
            if explicitly_not_found:
                continue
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
    "remap_crop_point_to_fullscreen",
    "resolve_and_refine_paths_with_zoom",
]
