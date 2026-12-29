"""Annotated Smart Cursor frame bundling and bilingual prompt context builder."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from app.overlay.cursor_tracker.trajectory import (
    DEFAULT_CURSOR_ROI_FRACTION,
    CursorGestureSummary,
    SmartCursorCaptureBundle,
)
from app.overlay.vision import crop_cursor_roi_jpeg


def _draw_reticle_on_bgr(
    canvas_bgr: Any,
    *,
    normalized_x: float,
    normalized_y: float,
    target_index: int,
) -> None:
    import cv2

    height, width = int(canvas_bgr.shape[0]), int(canvas_bgr.shape[1])
    center_x = max(0, min(width - 1, round(normalized_x * width)))
    center_y = max(0, min(height - 1, round(normalized_y * height)))
    radius = max(14, min(32, round(min(width, height) * 0.022)))
    tick = max(6, radius // 2)

    accent_color = (120, 235, 80) if target_index == 1 else (255, 200, 60)
    outline_color = (10, 12, 16)

    cv2.circle(canvas_bgr, (center_x, center_y), radius, outline_color, 5, cv2.LINE_AA)
    cv2.circle(canvas_bgr, (center_x, center_y), radius, accent_color, 2, cv2.LINE_AA)

    for offset_x, offset_y in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        start_point = (
            center_x + offset_x * (radius - 2),
            center_y + offset_y * (radius - 2),
        )
        end_point = (
            center_x + offset_x * (radius + tick),
            center_y + offset_y * (radius + tick),
        )
        cv2.line(canvas_bgr, start_point, end_point, outline_color, 4, cv2.LINE_AA)
        cv2.line(canvas_bgr, start_point, end_point, accent_color, 2, cv2.LINE_AA)

    badge_x = min(width - 18, max(18, center_x + radius + 8))
    badge_y = max(18, min(height - 18, center_y - radius))
    cv2.circle(canvas_bgr, (badge_x, badge_y), 13, outline_color, -1, cv2.LINE_AA)
    cv2.circle(canvas_bgr, (badge_x, badge_y), 11, accent_color, -1, cv2.LINE_AA)
    label_text = str(target_index)
    cv2.putText(
        canvas_bgr,
        label_text,
        (badge_x - 5, badge_y + 5),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.52,
        outline_color,
        2,
        cv2.LINE_AA,
    )


def _draw_dashed_lasso_on_bgr(
    canvas_bgr: Any,
    lasso_box_2d: tuple[int, int, int, int],
) -> None:
    import cv2

    height, width = int(canvas_bgr.shape[0]), int(canvas_bgr.shape[1])
    ymin, xmin, ymax, xmax = lasso_box_2d
    pixel_x0 = max(0, min(width - 1, round((xmin / 1000.0) * width)))
    pixel_y0 = max(0, min(height - 1, round((ymin / 1000.0) * height)))
    pixel_x1 = max(0, min(width - 1, round((xmax / 1000.0) * width)))
    pixel_y1 = max(0, min(height - 1, round((ymax / 1000.0) * height)))

    outline_color = (10, 12, 16)
    accent_color = (255, 220, 64)
    dash_length = 14
    gap_length = 8

    edges = (
        ((pixel_x0, pixel_y0), (pixel_x1, pixel_y0)),
        ((pixel_x1, pixel_y0), (pixel_x1, pixel_y1)),
        ((pixel_x1, pixel_y1), (pixel_x0, pixel_y1)),
        ((pixel_x0, pixel_y1), (pixel_x0, pixel_y0)),
    )
    for (start_x, start_y), (end_x, end_y) in edges:
        edge_length = math.hypot(end_x - start_x, end_y - start_y)
        if edge_length <= 0:
            continue
        step = dash_length + gap_length
        distance = 0.0
        while distance < edge_length:
            segment_end = min(edge_length, distance + dash_length)
            t0 = distance / edge_length
            t1 = segment_end / edge_length
            point_a = (
                round(start_x + (end_x - start_x) * t0),
                round(start_y + (end_y - start_y) * t0),
            )
            point_b = (
                round(start_x + (end_x - start_x) * t1),
                round(start_y + (end_y - start_y) * t1),
            )
            cv2.line(canvas_bgr, point_a, point_b, outline_color, 5, cv2.LINE_AA)
            cv2.line(canvas_bgr, point_a, point_b, accent_color, 2, cv2.LINE_AA)
            distance += step


def _build_cursor_prompt_context(
    gesture: CursorGestureSummary,
    *,
    crop_count: int,
) -> tuple[str, str]:
    if gesture.gesture_kind == "none" or not gesture.dwell_targets:
        return "", ""

    if gesture.gesture_kind == "region_lasso" and gesture.lasso_box_2d is not None:
        box_list = list(gesture.lasso_box_2d)
        context_zh = (
            f"[鼠标指点上下文] 玩家在提问时用鼠标圈选了区域（`box_2d={box_list}`，[0..1000] 归一化）。"
            f"图 1 已用青色虚线框标出玩家圈选的范围"
            f"{'，图 2 为该区域的 1:1 放大特写。' if crop_count >= 1 else '。'}"
            "请直接围绕该圈选区域作答，不要反问玩家指的是哪里。"
        )
        context_en = (
            f"[Smart Cursor] The player circled a screen region while asking (`box_2d={box_list}`, normalized [0..1000]). "
            f"Image #1 marks the circled region with a dashed cyan box"
            f"{', and Image #2 is a zoomed 1:1 crop of that region.' if crop_count >= 1 else '.'} "
            "Answer directly about the circled region without asking them to clarify."
        )
        return context_zh, context_en

    target_descriptions_zh: list[str] = []
    target_descriptions_en: list[str] = []
    for target in gesture.dwell_targets:
        yx_list = list(target.point_yx)
        target_descriptions_zh.append(
            f"#{target.target_index} 坐标 [y,x]={yx_list}（停留 {target.dwell_duration_seconds:.2f}s）"
        )
        target_descriptions_en.append(
            f"#{target.target_index} at [y,x]={yx_list} (dwelled {target.dwell_duration_seconds:.2f}s)"
        )

    joined_zh = "；".join(target_descriptions_zh)
    joined_en = "; ".join(target_descriptions_en)
    if crop_count > 0:
        crop_note_zh = (
            f"随后附带 {crop_count} 张按编号顺序对应的 1:1 高清局部特写裁图。"
            if crop_count > 1
            else "图 2 为准星 #1 周围的 1:1 高清局部特写裁图。"
        )
        crop_note_en = (
            f"The next {crop_count} images are zoomed 1:1 high-detail crops matching those numbered markers in order."
            if crop_count > 1
            else "Image #2 is a zoomed 1:1 high-detail crop centered on marker #1."
        )
    else:
        crop_note_zh = ""
        crop_note_en = ""

    context_zh = (
        f"[鼠标指点上下文] 玩家说话/提问期间鼠标明确指向：{joined_zh}。"
        f"图 1 为驻留时刻的原始游戏画面（已在副本上叠加准星编号，未修改原图）。{crop_note_zh}"
        "若游戏将当前悬停物品/技能的详情面板或 Tooltip 固定渲染在图 1 角落或侧边，请同时结合该详情面板判断。"
        "请优先直接回答玩家鼠标所指的物品/技能/区域，无需再反问名字。"
    )
    context_en = (
        f"[Smart Cursor] While asking, the player pointed at: {joined_en}. "
        f"Image #1 is the keyframe captured during their dwell (reticle marker(s) drawn on a copy). {crop_note_en} "
        "Also inspect any active item/skill detail or tooltip panel rendered at a fixed corner or side of Image #1. "
        "Directly address the hovered/pointed target(s) without asking the player to name them."
    )
    return context_zh, context_en


def build_smart_cursor_bundle(
    gesture: CursorGestureSummary,
    *,
    keyframes_by_sequence: Mapping[int, Any] | None = None,
    fallback_frame: Any | None = None,
    max_side: int = 1920,
    jpeg_quality: int = 85,
) -> SmartCursorCaptureBundle:
    """Build annotated full-frame + 1:1 ROI JPEG images without mutating source frames."""
    from app.encode import encode_jpeg

    available_frames = keyframes_by_sequence or {}
    primary_frame: Any | None = None
    if gesture.dwell_targets:
        preferred_sequence = gesture.dwell_targets[0].nearest_frame_sequence
        if preferred_sequence is not None and preferred_sequence in available_frames:
            primary_frame = available_frames[preferred_sequence]
    if primary_frame is None:
        primary_frame = fallback_frame

    if primary_frame is None:
        return SmartCursorCaptureBundle(
            gesture=gesture,
            primary_frame_bgr=None,
            primary_frame_sequence=None,
            images_jpeg=(),
            prompt_context_zh="",
            prompt_context_en="",
        )

    raw_frame_bgr = primary_frame.image_bgr
    primary_frame_sequence = getattr(primary_frame, "sequence", None)

    if gesture.gesture_kind == "none" or not gesture.dwell_targets:
        full_jpeg = encode_jpeg(raw_frame_bgr, max_side=max_side, quality=jpeg_quality)
        return SmartCursorCaptureBundle(
            gesture=gesture,
            primary_frame_bgr=raw_frame_bgr,
            primary_frame_sequence=primary_frame_sequence,
            images_jpeg=(full_jpeg,),
            prompt_context_zh="",
            prompt_context_en="",
        )

    # Always draw markers on a defensive copy so raw_frame_bgr stays clean for icon crops.
    annotated_copy_bgr = raw_frame_bgr.copy()
    if gesture.gesture_kind == "region_lasso" and gesture.lasso_box_2d is not None:
        _draw_dashed_lasso_on_bgr(annotated_copy_bgr, gesture.lasso_box_2d)
    else:
        for target in gesture.dwell_targets[:2]:
            _draw_reticle_on_bgr(
                annotated_copy_bgr,
                normalized_x=target.normalized_x,
                normalized_y=target.normalized_y,
                target_index=target.target_index,
            )

    images_list: list[bytes] = [
        encode_jpeg(annotated_copy_bgr, max_side=max_side, quality=jpeg_quality)
    ]
    crop_count = 0

    if gesture.gesture_kind == "region_lasso" and gesture.lasso_box_2d is not None:
        ymin, xmin, ymax, xmax = gesture.lasso_box_2d
        span_fraction = max(0.16, min(0.60, max(ymax - ymin, xmax - xmin) / 1000.0 + 0.08))
        center_target = gesture.dwell_targets[0]
        crop_result = crop_cursor_roi_jpeg(
            raw_frame_bgr,
            (center_target.normalized_x, center_target.normalized_y),
            roi_fraction=span_fraction,
            max_side=768,
            quality=88,
        )
        if crop_result is not None:
            images_list.append(crop_result[0])
            crop_count = 1
    else:
        for target in gesture.dwell_targets[:2]:
            target_frame = (
                available_frames.get(target.nearest_frame_sequence, primary_frame)
                if target.nearest_frame_sequence is not None
                else primary_frame
            )
            crop_result = crop_cursor_roi_jpeg(
                target_frame.image_bgr,
                (target.normalized_x, target.normalized_y),
                roi_fraction=DEFAULT_CURSOR_ROI_FRACTION,
                max_side=768,
                quality=88,
            )
            if crop_result is not None:
                images_list.append(crop_result[0])
                crop_count += 1

    prompt_zh, prompt_en = _build_cursor_prompt_context(
        gesture,
        crop_count=crop_count,
    )
    return SmartCursorCaptureBundle(
        gesture=gesture,
        primary_frame_bgr=raw_frame_bgr,
        primary_frame_sequence=primary_frame_sequence,
        images_jpeg=tuple(images_list),
        prompt_context_zh=prompt_zh,
        prompt_context_en=prompt_en,
    )
