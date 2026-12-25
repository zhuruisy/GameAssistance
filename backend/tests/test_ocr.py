"""Offline and local-CPU smoke tests for ``app.ocr`` (runtime & calibrator)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.engines.base import EngineEvent, EngineRequest, ReplyDone, ReplyResult, TextDelta
from app.ocr import (
    HudCalibrationResult,
    HudOcrRuntime,
    calibrate_hud_regions,
    detect_full_frame_text_boxes,
    extract_rapidocr_text_and_confidence,
    normalize_and_coerce_ocr_value,
)
from app.state import (
    HudRegionSpec,
    MatchState,
    StateSource,
    load_game_profile,
    parse_hud_regions_json,
)


class _FakeStructuredCalibrationEngine:
    """Fake ``StructuredJsonCapable`` strong engine for HUD region calibration."""

    def __init__(self, response_payload: dict[str, Any]) -> None:
        self._response_payload = response_payload
        self.requests: list[tuple[EngineRequest, Mapping[str, Any] | None]] = []

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        text = json.dumps(self._response_payload, ensure_ascii=False)
        yield TextDelta(text=text)
        yield ReplyDone(
            result=ReplyResult(
                text=text,
                model="fake-gemini-4-neon",
                ttft_s=0.1,
                total_s=0.2,
                input_tokens=400,
                output_tokens=80,
                reasoning_tokens=10,
            )
        )

    async def generate_json(
        self,
        request: EngineRequest,
        *,
        response_json_schema: Mapping[str, Any] | None = None,
    ) -> ReplyResult:
        self.requests.append((request, response_json_schema))
        return ReplyResult(
            text=json.dumps(self._response_payload, ensure_ascii=False),
            model="fake-gemini-4-neon",
            ttft_s=0.1,
            total_s=0.2,
            input_tokens=400,
            output_tokens=80,
            reasoning_tokens=10,
        )

    async def aclose(self) -> None:
        return None


def _make_hud_canvas(clock_text: str = "13:49", gold_text: str = "1106") -> np.ndarray:
    canvas = np.full((720, 1280, 3), 24, dtype=np.uint8)
    cv2.putText(
        canvas,
        clock_text,
        (590, 58),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.1,
        (245, 245, 245),
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        gold_text,
        (1070, 690),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.1,
        (245, 220, 90),
        2,
        cv2.LINE_AA,
    )
    return canvas


class TestOcrLazyImport(unittest.TestCase):
    def test_importing_app_ocr_does_not_load_onnx_or_rapidocr_eagerly(self) -> None:
        backend_directory = Path(__file__).resolve().parents[1]
        code = (
            "import sys, app.ocr; "
            "assert 'rapidocr_onnxruntime' not in sys.modules; "
            "assert 'onnxruntime' not in sys.modules; "
            "print('LAZY_OK')"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(backend_directory),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            msg=f"stderr={completed.stderr!r} stdout={completed.stdout!r}",
        )
        self.assertIn("LAZY_OK", completed.stdout)


class TestOcrNormalizationAndRuntime(unittest.TestCase):
    def test_extract_and_coerce_helpers(self) -> None:
        text, confidence = extract_rapidocr_text_and_confidence(
            ([["13:49", 0.995]], [0.005])
        )
        self.assertEqual(text, "13:49")
        self.assertAlmostEqual(confidence, 0.995, places=3)

        det_text, det_confidence = extract_rapidocr_text_and_confidence(
            ([[[[0, 0], [10, 0], [10, 10], [0, 10]], "1106", 0.98]], [0.05])
        )
        self.assertEqual(det_text, "1106")
        self.assertAlmostEqual(det_confidence, 0.98, places=3)

        self.assertEqual(
            normalize_and_coerce_ocr_value("13：49", r"\d{1,2}:\d{2}", "str"),
            "13:49",
        )
        self.assertEqual(
            normalize_and_coerce_ocr_value("Gold 1,250", r"[\d,]+", "int"),
            1250,
        )
        self.assertAlmostEqual(
            normalize_and_coerce_ocr_value("3.5s", r"\d+\.\d+", "float") or 0.0,
            3.5,
        )
        self.assertIsNone(
            normalize_and_coerce_ocr_value("出售物品", r"^\d+$", "int")
        )

    def test_pixel_delta_gate_skips_unchanged_crops_and_rejects_occluded_dirty_reads(
        self,
    ) -> None:
        gold_region = HudRegionSpec(
            field_name="gold",
            label="金币",
            normalized_box=(0.82, 0.90, 0.95, 0.99),
            extraction_regex=r"^\d+$",
            value_type="int",
            upscale_factor=2,
            min_confidence=0.70,
        )
        scripted_responses: list[Any] = [
            ([["1106", 0.99]], [0.004]),
            ([["出售", 0.96]], [0.004]),  # Tooltip occluded box -> must reject
            ([["1350", 0.99]], [0.004]),  # Tooltip closed -> new valid reading
        ]
        ocr_calls = 0

        def fake_ocr(image: np.ndarray, **kwargs: Any) -> Any:
            nonlocal ocr_calls
            del image
            self.assertFalse(kwargs.get("use_det"))
            self.assertTrue(kwargs.get("use_rec"))
            ocr_calls += 1
            return scripted_responses.pop(0)

        runtime = HudOcrRuntime([gold_region], ocr_callable=fake_ocr)
        match_state = MatchState(game_slug="dota-2")

        frame_one = _make_hud_canvas(gold_text="1106")
        first_readings = runtime.read_changed_regions(frame_one)
        self.assertEqual(ocr_calls, 1)
        self.assertEqual(len(first_readings), 1)
        self.assertEqual(first_readings[0].value, 1106)
        match_state.set_field(
            first_readings[0].field_name,
            first_readings[0].value,
            label=first_readings[0].label,
            source=StateSource.OCR,
            frame_sequence=1,
            confidence=first_readings[0].confidence,
        )

        # Identical frame: pixel-delta gate skips ONNX call completely.
        second_readings = runtime.read_changed_regions(frame_one.copy())
        self.assertEqual(ocr_calls, 1)
        self.assertEqual(second_readings, [])

        # Occluded crop (tooltip popup): pixels change, OCR runs, regex rejects dirty text.
        occluded_frame = frame_one.copy()
        occluded_frame[640:715, 1040:1220] = (180, 120, 60)
        third_readings = runtime.read_changed_regions(occluded_frame)
        self.assertEqual(ocr_calls, 2)
        self.assertEqual(third_readings, [])
        preserved = match_state.get_field("gold")
        assert preserved is not None
        self.assertEqual(preserved.value, 1106)

        # Tooltip disappears and gold changed -> OCR re-reads and updates cleanly.
        frame_updated = _make_hud_canvas(gold_text="1350")
        fourth_readings = runtime.read_changed_regions(frame_updated)
        self.assertEqual(ocr_calls, 3)
        self.assertEqual(len(fourth_readings), 1)
        self.assertEqual(fourth_readings[0].value, 1350)

    def test_real_rapidocr_smoke_reads_synthetic_hud_crops(self) -> None:
        canvas = _make_hud_canvas(clock_text="13:49", gold_text="1106")
        regions = (
            HudRegionSpec(
                field_name="match_clock",
                label="时间",
                normalized_box=(0.45, 0.03, 0.56, 0.10),
                extraction_regex=r"\d{1,2}:\d{2}",
                value_type="str",
            ),
            HudRegionSpec(
                field_name="gold",
                label="金币",
                normalized_box=(0.82, 0.90, 0.95, 0.99),
                extraction_regex=r"\d+",
                value_type="int",
            ),
        )
        runtime = HudOcrRuntime(regions)
        readings = runtime.read_changed_regions(canvas)
        values = {reading.field_name: reading.value for reading in readings}
        self.assertEqual(values.get("match_clock"), "13:49")
        self.assertEqual(values.get("gold"), 1106)


class TestHudCalibrator(unittest.IsolatedAsyncioTestCase):
    async def test_calibrate_hud_regions_pads_boxes_filters_bad_regex_and_saves_json(
        self,
    ) -> None:
        canvas = _make_hud_canvas(clock_text="13:49", gold_text="1106")

        def fake_full_frame_ocr(image: np.ndarray, **kwargs: Any) -> Any:
            del image
            self.assertTrue(kwargs.get("use_det"))
            return (
                [
                    [[[585, 25], [695, 25], [695, 65], [585, 65]], "13:49", 0.99],
                    [[[1065, 655], [1170, 655], [1170, 698], [1065, 698]], "1106", 0.98],
                    [[[20, 20], [120, 20], [120, 50], [20, 50]], "Menu", 0.95],
                ],
                [0.12],
            )

        annotated, boxes = detect_full_frame_text_boxes(
            canvas, ocr_callable=fake_full_frame_ocr
        )
        self.assertEqual(annotated.shape, canvas.shape)
        self.assertEqual(len(boxes), 3)
        self.assertEqual(boxes[0].box_id, 1)
        self.assertEqual(boxes[0].raw_text, "13:49")

        fake_engine = _FakeStructuredCalibrationEngine(
            {
                "regions": [
                    {
                        "box_id": 1,
                        "field_name": "match_clock",
                        "label": "比赛时间",
                        "extraction_regex": r"\d{1,2}:\d{2}",
                        "value_type": "str",
                    },
                    {
                        "box_id": 2,
                        "field_name": "gold",
                        "label": "金币",
                        "extraction_regex": r"\d+",
                        "value_type": "int",
                    },
                    {
                        # Regex does not match "Menu" -> must be self-check filtered out
                        "box_id": 3,
                        "field_name": "bad_menu",
                        "label": "误标菜单",
                        "extraction_regex": r"^\d+$",
                        "value_type": "int",
                    },
                ]
            }
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            profile = load_game_profile(
                "Dota 2", games_directory=Path(temporary_directory)
            )
            result = await calibrate_hud_regions(
                canvas,
                profile=profile,
                model_engine=fake_engine,
                ocr_callable=fake_full_frame_ocr,
            )

            self.assertIsInstance(result, HudCalibrationResult)
            self.assertEqual(result.game_slug, "dota-2")
            self.assertEqual(result.candidate_boxes_count, 3)
            self.assertEqual(result.model, "fake-gemini-4-neon")
            self.assertEqual(
                [region.field_name for region in result.regions],
                ["match_clock", "gold"],
            )
            # Box should be padded wider than raw detection for growing digits.
            self.assertLess(
                result.regions[1].normalized_box[0],
                boxes[1].normalized_box[0],
            )
            self.assertGreater(
                result.regions[1].normalized_box[2],
                boxes[1].normalized_box[2],
            )
            self.assertTrue(result.saved_path.is_file())
            reloaded = parse_hud_regions_json(result.saved_path)
            self.assertEqual(len(reloaded), 2)
            self.assertEqual(reloaded[1].value_type, "int")
            # Bare \d+ integer regexes are auto-upgraded to support thousands commas (e.g. "14,714").
            self.assertEqual(reloaded[1].extraction_regex, r"\d[\d,]*")
            self.assertEqual(
                normalize_and_coerce_ocr_value(
                    "14,714", reloaded[1].extraction_regex, "int"
                ),
                14714,
            )

    async def test_calibrate_hud_regions_with_zero_detections_skips_llm_call(self) -> None:
        canvas = _make_hud_canvas()
        fake_engine = _FakeStructuredCalibrationEngine({"regions": []})

        with tempfile.TemporaryDirectory() as temporary_directory:
            profile = load_game_profile(
                "Empty Game", games_directory=Path(temporary_directory)
            )
            result = await calibrate_hud_regions(
                canvas,
                profile=profile,
                model_engine=fake_engine,
                ocr_callable=lambda image, **kwargs: ([], [0.01]),
            )
            self.assertEqual(result.regions, ())
            self.assertIsNone(result.model)
            self.assertEqual(len(fake_engine.requests), 0)
            self.assertTrue(result.saved_path.is_file())


if __name__ == "__main__":
    unittest.main()
