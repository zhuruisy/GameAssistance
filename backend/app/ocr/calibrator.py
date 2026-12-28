"""Configuration-time HUD OCR auto-calibration via RapidOCR + strong vision model.

Pipeline:
1. Run full-frame ``RapidOCR(use_det=True)`` once on a clean gameplay frame to
   discover readable text boxes (unreadable stylized fonts are excluded early).
2. Draw numbered red bounding boxes ``[#1]``, ``[#2]``, ... and pass the
   annotated JPEG + numbered text table to the ``strong`` vision tier.
3. Claim stable numeric/timer HUD boxes as strict JSON, expand each box
   slightly for growing digits, self-check the regex against the live OCR text,
   and persist atomically to ``games/<slug>/hud_regions.json``.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Mapping
from typing import Any

import cv2
import numpy as np

from app.config import AppLanguage
from app.encode import encode_jpeg
from app.engines.base import (
    Engine,
    EngineRequest,
    StructuredJsonCapable,
    collect_stream,
)
from app.ocr.runtime import (
    DEFAULT_OCR_CANVAS_MAX_SIDE,
    create_rapidocr_engine,
    normalize_and_coerce_ocr_value,
    resize_to_max_side,
)
from app.ocr.types import DetectedTextBox, HudCalibrationResult, OcrCallable
from app.state import GameProfile, HudRegionSpec, HudValueType, save_hud_regions_json

DEFAULT_DETECTION_MIN_CONFIDENCE = 0.60
DEFAULT_HORIZONTAL_PADDING = 0.012
DEFAULT_VERTICAL_PADDING = 0.004

HUD_CALIBRATION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "regions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "box_id": {"type": "integer"},
                    "field_name": {"type": "string"},
                    "label": {"type": "string"},
                    "extraction_regex": {"type": "string"},
                    "value_type": {
                        "type": "string",
                        "enum": ["str", "int", "float"],
                    },
                },
                "required": [
                    "box_id",
                    "field_name",
                    "label",
                    "extraction_regex",
                    "value_type",
                ],
            },
        }
    },
    "required": ["regions"],
}

HUD_CALIBRATION_SYSTEM_PROMPT = (
    "你是游戏 HUD 界面结构标注专家。你会收到一张带红色编号框 `[#1]`, `[#2]`, ... 的游戏对局截图"
    "和对应的本地 OCR 初检文字表。\n"
    "请只挑选固定在屏幕 HUD 位置、且对局内高频变化的**核心数字或计时器**框（例如：比赛时间 clock、金币 gold、"
    "血量 hp、法力 mana、击杀死亡助攻 kda、子弹 ammo、回合数 round、天数 day），最多选 6 个。\n"
    "严格要求：\n"
    "1. 绝不选悬浮在 3D 场景里的飘字、会随商店/页面切换而移动位置的商品价格或卡牌属性数字、聊天框消息、英雄名字、版本号、FPS/Ping 或静态按钮文字。\n"
    "2. `box_id` 必须严格对应输入表里的编号。\n"
    "3. `field_name` 用简短英文 snake_case（如 `match_clock`、`gold`、`hp`、`kda`），`label` 用简洁中文名。\n"
    "4. `extraction_regex` 必须能直接匹配该框当前读到的数字格式（例如 `\\d{1,2}:\\d{2}`、`\\d[\\d,]*`（用于可能带千分位逗号的金币/财产总和/分数）、`\\d+\\s*/\\s*\\d+`）。\n"
    "5. 如果没有合适的稳定 HUD 数值框，返回 `{\"regions\": []}`。\n"
    "只输出严格 JSON 对象，不要输出任何额外解释。"
)


HUD_CALIBRATION_SYSTEM_PROMPT_EN = (
    "You are a game HUD layout annotation specialist. You will receive a gameplay screenshot with numbered red boxes "
    "`[#1]`, `[#2]`, ... and the matching local OCR initial text table.\n"
    "Select only fixed HUD locations holding **core frequently-updating numbers or timers** (e.g. match clock, gold, "
    "HP, mana, KDA, ammo, round, day), up to 6 boxes.\n"
    "Strict rules:\n"
    "1. Never select floating 3D world numbers, shop prices or card stats that shift across pages, chat lines, hero names, version numbers, FPS/Ping, or static buttons.\n"
    "2. `box_id` must match the exact ID from the input table.\n"
    "3. Use concise snake_case English `field_name` (e.g. `match_clock`, `gold`, `hp`, `kda`) and concise English `label` (e.g. `Clock`, `Gold`, `HP`, `KDA`).\n"
    "4. `extraction_regex` must directly match the current live OCR reading (e.g. `\\d{1,2}:\\d{2}`, `\\d[\\d,]*` for integers that may contain thousands commas like gold/net worth/score, `\\d+\\s*/\\s*\\d+`).\n"
    "5. If no stable numeric HUD boxes exist, return `{\"regions\": []}`.\n"
    "Output a strict JSON object only with no extra text."
)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from raw or markdown-fenced model output."""
    cleaned = raw_text.strip()
    if not cleaned:
        raise ValueError("Model returned empty JSON text.")

    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    candidate_text = fence_match.group(1) if fence_match is not None else cleaned
    try:
        parsed = json.loads(candidate_text)
    except json.JSONDecodeError:
        first_brace = candidate_text.find("{")
        last_brace = candidate_text.rfind("}")
        if first_brace == -1 or last_brace <= first_brace:
            raise ValueError("No valid JSON object found in model output.") from None
        parsed = json.loads(candidate_text[first_brace : last_brace + 1])

    if not isinstance(parsed, dict):
        raise ValueError("Parsed calibration payload must be a JSON object.")
    return parsed


def _clamp_unit(value: float) -> float:
    return max(0.0, min(1.0, value))


def _pad_normalized_box(
    normalized_box: tuple[float, float, float, float],
    *,
    horizontal_padding: float,
    vertical_padding: float,
) -> tuple[float, float, float, float]:
    x0 = _clamp_unit(normalized_box[0] - horizontal_padding)
    y0 = _clamp_unit(normalized_box[1] - vertical_padding)
    x1 = _clamp_unit(normalized_box[2] + horizontal_padding)
    y1 = _clamp_unit(normalized_box[3] + vertical_padding)
    if x1 <= x0:
        x1 = min(1.0, x0 + 0.01)
    if y1 <= y0:
        y1 = min(1.0, y0 + 0.01)
    return (x0, y0, x1, y1)


def detect_full_frame_text_boxes(
    image_bgr: np.ndarray,
    *,
    ocr_callable: OcrCallable | None = None,
    max_side: int = DEFAULT_OCR_CANVAS_MAX_SIDE,
    min_confidence: float = DEFAULT_DETECTION_MIN_CONFIDENCE,
) -> tuple[np.ndarray, list[DetectedTextBox]]:
    """Run one full-frame ``RapidOCR(use_det=True)`` pass and draw numbered boxes."""
    canvas_bgr = resize_to_max_side(image_bgr, max_side=max_side)
    height, width = canvas_bgr.shape[:2]
    annotated_bgr = canvas_bgr.copy()

    ocr_engine = ocr_callable if ocr_callable is not None else create_rapidocr_engine()
    raw_output = ocr_engine(canvas_bgr, use_det=True, use_cls=False, use_rec=True)
    result_body = raw_output[0] if isinstance(raw_output, tuple) else raw_output
    if not isinstance(result_body, list):
        return annotated_bgr, []

    detected_boxes: list[DetectedTextBox] = []
    next_box_id = 1
    for entry in result_body:
        if not isinstance(entry, (list, tuple)) or len(entry) < 3:
            continue
        polygon, raw_text_value, raw_score = entry[0], entry[1], entry[2]
        if not isinstance(raw_text_value, str) or not raw_text_value.strip():
            continue
        try:
            confidence = float(raw_score)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(confidence) or confidence < min_confidence:
            continue

        try:
            xs = [float(point[0]) for point in polygon]
            ys = [float(point[1]) for point in polygon]
        except (TypeError, ValueError, IndexError):
            continue
        if not xs or not ys:
            continue

        pixel_x0 = max(0, min(width - 1, int(math.floor(min(xs)))))
        pixel_y0 = max(0, min(height - 1, int(math.floor(min(ys)))))
        pixel_x1 = max(pixel_x0 + 1, min(width, int(math.ceil(max(xs)))))
        pixel_y1 = max(pixel_y0 + 1, min(height, int(math.ceil(max(ys)))))

        normalized_box = (
            pixel_x0 / float(width),
            pixel_y0 / float(height),
            pixel_x1 / float(width),
            pixel_y1 / float(height),
        )
        detected_box = DetectedTextBox(
            box_id=next_box_id,
            normalized_box=normalized_box,
            pixel_box=(pixel_x0, pixel_y0, pixel_x1, pixel_y1),
            raw_text=raw_text_value.strip(),
            confidence=min(1.0, max(0.0, confidence)),
        )
        detected_boxes.append(detected_box)

        cv2.rectangle(
            annotated_bgr,
            (pixel_x0, pixel_y0),
            (pixel_x1, pixel_y1),
            (36, 36, 235),
            2,
        )
        tag_y = pixel_y0 - 4 if pixel_y0 >= 18 else min(height - 4, pixel_y1 + 14)
        cv2.putText(
            annotated_bgr,
            f"#{next_box_id}",
            (pixel_x0, tag_y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (36, 36, 235),
            2,
            cv2.LINE_AA,
        )
        next_box_id += 1

    return annotated_bgr, detected_boxes


def _build_calibration_prompt_text(
    *,
    profile: GameProfile,
    detected_boxes: list[DetectedTextBox],
    language: AppLanguage = "zh-CN",
) -> str:
    is_english = language == "en"
    sections: list[str] = [
        f"Target game: `{profile.game_slug}`"
        if is_english
        else f"目标游戏：`{profile.game_slug}`"
    ]
    if profile.wiki_markdown:
        heading = "## Game Knowledge Reference" if is_english else "## 游戏知识参考"
        sections.append(f"{heading}\n{profile.wiki_markdown[:1500]}")

    table_lines = [
        "## Local RapidOCR Full-Frame Candidate Boxes"
        if is_english
        else "## 本地 RapidOCR 全图初检候选框"
    ]
    for box in detected_boxes:
        x0, y0, x1, y1 = box.normalized_box
        table_lines.append(
            f"- `#{box.box_id}`: text={box.raw_text!r} "
            f"(conf={box.confidence:.2f}, box=[{x0:.3f}, {y0:.3f}, {x1:.3f}, {y1:.3f}])"
        )
    sections.append("\n".join(table_lines))
    sections.append(
        "Select stable core numeric/timer HUD boxes from the annotated screenshot and return strict JSON."
        if is_english
        else "请结合标注截图选出稳定的 HUD 核心数值/计时器框，输出严格 JSON。"
    )
    return "\n\n".join(sections)


async def calibrate_hud_regions(
    image_bgr: np.ndarray,
    *,
    profile: GameProfile,
    model_engine: Engine,
    ocr_callable: OcrCallable | None = None,
    max_side: int = DEFAULT_OCR_CANVAS_MAX_SIDE,
    horizontal_padding: float = DEFAULT_HORIZONTAL_PADDING,
    vertical_padding: float = DEFAULT_VERTICAL_PADDING,
    save_empty: bool = True,
    language: AppLanguage = "zh-CN",
    progress_callback: Any | None = None,
) -> HudCalibrationResult:
    """Auto-calibrate ``games/<slug>/hud_regions.json`` from one live gameplay frame."""
    target_path = (
        profile.hud_regions_json_path
        if profile.hud_regions_json_path is not None
        else (profile.directory / "hud_regions.json")
    )

    annotated_bgr, detected_boxes = await asyncio.to_thread(
        detect_full_frame_text_boxes,
        image_bgr,
        ocr_callable=ocr_callable,
        max_side=max_side,
    )
    if not detected_boxes:
        if save_empty:
            saved_path = save_hud_regions_json(
                target_path,
                game_slug=profile.game_slug,
                regions=(),
            )
        else:
            saved_path = target_path
        return HudCalibrationResult(
            game_slug=profile.game_slug,
            regions=(),
            saved_path=saved_path,
            candidate_boxes_count=0,
            model=None,
        )

    if callable(progress_callback):
        progress_callback("claiming_hud_regions", f"{len(detected_boxes)}")
    annotated_jpeg = await asyncio.to_thread(
        encode_jpeg, annotated_bgr, max_side=max_side
    )
    prompt_text = _build_calibration_prompt_text(
        profile=profile,
        detected_boxes=detected_boxes,
        language=language,
    )
    instructions = (
        HUD_CALIBRATION_SYSTEM_PROMPT_EN
        if language == "en"
        else HUD_CALIBRATION_SYSTEM_PROMPT
    )
    request = EngineRequest(
        instructions=instructions,
        text=prompt_text,
        images=[annotated_jpeg],
        mime_type="image/jpeg",
        tier="strong",
    )
    if isinstance(model_engine, StructuredJsonCapable):
        reply_result = await model_engine.generate_json(
            request,
            response_json_schema=HUD_CALIBRATION_JSON_SCHEMA,
        )
    else:
        reply_result = await collect_stream(model_engine.stream(request))

    payload = _extract_json_object(reply_result.text)
    raw_regions = payload.get("regions")
    if not isinstance(raw_regions, list):
        raw_regions = []

    boxes_by_id = {box.box_id: box for box in detected_boxes}
    calibrated_regions: list[HudRegionSpec] = []
    seen_field_names: set[str] = set()

    for entry in raw_regions:
        if not isinstance(entry, Mapping):
            continue
        raw_box_id = entry.get("box_id")
        if isinstance(raw_box_id, bool) or not isinstance(raw_box_id, int):
            continue
        matched_box = boxes_by_id.get(raw_box_id)
        if matched_box is None:
            continue

        raw_field_name = str(entry.get("field_name", "")).strip()
        raw_label = str(entry.get("label", "")).strip() or raw_field_name
        raw_regex = str(entry.get("extraction_regex", "")).strip()
        raw_value_type = str(entry.get("value_type", "str")).strip()
        if not raw_field_name or not raw_regex or raw_field_name in seen_field_names:
            continue
        if raw_value_type not in ("str", "int", "float"):
            raw_value_type = "str"
        typed_value_type: HudValueType = raw_value_type  # type: ignore[assignment]
        if typed_value_type == "int" and raw_regex == r"\d+":
            # Upgrade bare \d+ so growing thousands-comma numbers (e.g. "14,714")
            # are never truncated at the comma.
            raw_regex = r"\d[\d,]*"

        # Self-check: drop claimed regions whose regex does not match the live OCR text.
        try:
            self_check_value = normalize_and_coerce_ocr_value(
                matched_box.raw_text,
                raw_regex,
                typed_value_type,
            )
        except re.error:
            continue
        if self_check_value is None:
            continue

        padded_box = _pad_normalized_box(
            matched_box.normalized_box,
            horizontal_padding=horizontal_padding,
            vertical_padding=vertical_padding,
        )
        try:
            spec = HudRegionSpec(
                field_name=raw_field_name,
                label=raw_label,
                normalized_box=padded_box,
                extraction_regex=raw_regex,
                value_type=typed_value_type,
            )
        except ValueError:
            continue
        seen_field_names.add(spec.field_name)
        calibrated_regions.append(spec)

    if calibrated_regions or save_empty:
        saved_path = save_hud_regions_json(
            target_path,
            game_slug=profile.game_slug,
            regions=calibrated_regions,
        )
    else:
        saved_path = target_path
    return HudCalibrationResult(
        game_slug=profile.game_slug,
        regions=tuple(calibrated_regions),
        saved_path=saved_path,
        candidate_boxes_count=len(detected_boxes),
        model=reply_result.model,
    )


__all__ = [
    "DEFAULT_DETECTION_MIN_CONFIDENCE",
    "DEFAULT_HORIZONTAL_PADDING",
    "DEFAULT_VERTICAL_PADDING",
    "HUD_CALIBRATION_JSON_SCHEMA",
    "HUD_CALIBRATION_SYSTEM_PROMPT",
    "HUD_CALIBRATION_SYSTEM_PROMPT_EN",
    "calibrate_hud_regions",
    "detect_full_frame_text_boxes",
]
