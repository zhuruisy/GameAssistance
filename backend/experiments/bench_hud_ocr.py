"""Step 9a.3: Isolated RapidOCR HUD crop feasibility & CPU latency benchmark.

Run without polluting ``backend/pyproject.toml`` via::

    uv --directory backend run --with rapidocr-onnxruntime python -m experiments.bench_hud_ocr

Evaluates fixed normalized HUD crop boxes across Dota 2, Counter-Strike 2, and
The Bazaar at production ``1280px`` capture resolution, measuring:
- Cold engine initialization latency and RSS memory footprint
- Warm single-box CPU inference latency (median / p95 over 15 runs) comparing
  full ``det+rec`` vs recognizer-only ``use_det=False`` (raw & 2x upscaled)
- Exact numeric/timer regex accuracy against verified screenshot ground truth
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import io
import re
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.capture import CAPTURES_DIR
from experiments.bench_fast_companion import extract_clean_gameplay_bgr


@dataclass(frozen=True)
class HudRegionCase:
    """One normalized HUD bounding box ``(x0, y0, x1, y1)`` in ``[0.0, 1.0]``."""

    region_id: str
    game_name: str
    image_path: Path
    crop_browser_chrome: bool
    normalized_box: tuple[float, float, float, float]
    expected_value: str
    extraction_regex: str


def _configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def current_process_rss_megabytes() -> float:
    """Query current process WorkingSetSize on Windows via stdlib ctypes (zero psutil dep)."""
    if sys.platform != "win32":
        return 0.0

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.wintypes.DWORD),
            ("PageFaultCount", ctypes.wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
    process_handle = ctypes.windll.kernel32.GetCurrentProcess()
    ok = ctypes.windll.psapi.GetProcessMemoryInfo(
        process_handle, ctypes.byref(counters), counters.cb
    )
    if not ok:
        return 0.0
    return counters.WorkingSetSize / (1024.0 * 1024.0)


def build_hud_cases() -> list[HudRegionCase]:
    """Define 10 representative HUD numeric crops across Dota 2, CS2, and The Bazaar."""
    test_cases_dir = CAPTURES_DIR / "test_cases"
    dota_image = CAPTURES_DIR / "watch-20261218-185644.png"
    cs2_image = (
        test_cases_dir / "02_counter-strike-2" / "keyframes" / "keyframe_05_0300s.png"
    )
    bazaar_image = CAPTURES_DIR / "20261130-032042.png"

    return [
        # Dota 2 (watch-20261218-185644.png: 1280x720 native clean frame)
        HudRegionCase(
            region_id="dota2_clock",
            game_name="Dota 2",
            image_path=dota_image,
            crop_browser_chrome=False,
            normalized_box=(0.482, 0.020, 0.518, 0.044),
            expected_value="13:49",
            extraction_regex=r"\d{1,2}:\d{2}",
        ),
        HudRegionCase(
            region_id="dota2_gold",
            game_name="Dota 2",
            image_path=dota_image,
            crop_browser_chrome=False,
            normalized_box=(0.848, 0.946, 0.896, 0.980),
            expected_value="1106",
            extraction_regex=r"\d+",
        ),
        HudRegionCase(
            region_id="dota2_hp",
            game_name="Dota 2",
            image_path=dota_image,
            crop_browser_chrome=False,
            normalized_box=(0.435, 0.933, 0.525, 0.964),
            expected_value="1220/1220",
            extraction_regex=r"\d+\s*/\s*\d+",
        ),
        HudRegionCase(
            region_id="dota2_kda",
            game_name="Dota 2",
            image_path=dota_image,
            crop_browser_chrome=False,
            normalized_box=(0.046, 0.060, 0.092, 0.084),
            expected_value="1/1/2",
            extraction_regex=r"\d+\s*/\s*\d+\s*/\s*\d+",
        ),
        # Counter-Strike 2 (keyframe_05_0300s.png inner 16:9 canvas)
        HudRegionCase(
            region_id="cs2_timer",
            game_name="CS2",
            image_path=cs2_image,
            crop_browser_chrome=True,
            normalized_box=(0.478, 0.004, 0.522, 0.036),
            expected_value="1:02",
            extraction_regex=r"\d{1,2}:\d{2}",
        ),
        HudRegionCase(
            region_id="cs2_health",
            game_name="CS2",
            image_path=cs2_image,
            crop_browser_chrome=True,
            normalized_box=(0.312, 0.934, 0.355, 0.985),
            expected_value="21",
            extraction_regex=r"\d+",
        ),
        HudRegionCase(
            region_id="cs2_money",
            game_name="CS2",
            image_path=cs2_image,
            crop_browser_chrome=True,
            normalized_box=(0.008, 0.942, 0.082, 0.986),
            expected_value="3400",
            extraction_regex=r"\d+",
        ),
        HudRegionCase(
            region_id="cs2_ammo",
            game_name="CS2",
            image_path=cs2_image,
            crop_browser_chrome=True,
            normalized_box=(0.625, 0.936, 0.672, 0.986),
            expected_value="30",
            extraction_regex=r"\d+",
        ),
        # The Bazaar (20261130-032042.png resized to 1280px max side)
        HudRegionCase(
            region_id="bazaar_hp",
            game_name="The Bazaar",
            image_path=bazaar_image,
            crop_browser_chrome=False,
            normalized_box=(0.468, 0.738, 0.530, 0.774),
            expected_value="300",
            extraction_regex=r"\d+",
        ),
        HudRegionCase(
            region_id="bazaar_gold",
            game_name="The Bazaar",
            image_path=bazaar_image,
            crop_browser_chrome=False,
            normalized_box=(0.748, 0.742, 0.786, 0.776),
            expected_value="15",
            extraction_regex=r"\d+",
        ),
    ]


def resize_to_1280_canvas(image_bgr: np.ndarray) -> np.ndarray:
    """Scale clean gameplay frame to 1280 max side (matching CaptureConfig.frame_max_side)."""
    height, width = image_bgr.shape[:2]
    longer_side = max(width, height)
    if longer_side <= 1280:
        return image_bgr
    scale = 1280.0 / float(longer_side)
    return cv2.resize(
        image_bgr,
        (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )


def crop_normalized_region(
    canvas_bgr: np.ndarray, box: tuple[float, float, float, float]
) -> np.ndarray:
    """Slice a normalized ``(x0, y0, x1, y1)`` crop out of ``canvas_bgr``."""
    height, width = canvas_bgr.shape[:2]
    x0 = max(0, min(width - 1, round(box[0] * width)))
    y0 = max(0, min(height - 1, round(box[1] * height)))
    x1 = max(x0 + 1, min(width, round(box[2] * width)))
    y1 = max(y0 + 1, min(height, round(box[3] * height)))
    return canvas_bgr[y0:y1, x0:x1].copy()


def normalize_extracted_value(raw_text: str, regex_pattern: str) -> str:
    """Apply regex extraction and strip internal whitespace for comparison."""
    compact = raw_text.strip().replace("：", ":")
    match = re.search(regex_pattern, compact)
    if not match:
        return ""
    return re.sub(r"\s+", "", match.group(0))


def extract_rapidocr_text(raw_output: Any) -> str:
    """Normalize return tuple/object across rapidocr_onnxruntime and rapidocr v3."""
    if raw_output is None:
        return ""
    # rapidocr_onnxruntime returns (result_list, elapse)
    result_body = raw_output[0] if isinstance(raw_output, tuple) else raw_output
    if result_body is None:
        return ""
    if hasattr(result_body, "txts") and result_body.txts:
        return " ".join(str(t) for t in result_body.txts)
    if isinstance(result_body, list):
        pieces: list[str] = []
        for entry in result_body:
            if isinstance(entry, (list, tuple)):
                # det+rec: [box, text, score] | rec-only: [text, score]
                if len(entry) >= 2 and isinstance(entry[1], str):
                    pieces.append(entry[1])
                elif len(entry) >= 1 and isinstance(entry[0], str):
                    pieces.append(entry[0])
        return " ".join(pieces)
    return str(result_body)


def main() -> int:
    _configure_utf8_console()
    parser = argparse.ArgumentParser(description="Benchmark local RapidOCR on HUD crops.")
    parser.add_argument("--save-crops-only", action="store_true")
    parser.add_argument("--iterations", type=int, default=15)
    args = parser.parse_args()

    crops_dir = CAPTURES_DIR / "hud-ocr-crops"
    crops_dir.mkdir(parents=True, exist_ok=True)

    cases = build_hud_cases()
    cropped_images: dict[str, np.ndarray] = {}
    canvas_cache: dict[tuple[Path, bool], np.ndarray] = {}

    for case in cases:
        cache_key = (case.image_path, case.crop_browser_chrome)
        if cache_key not in canvas_cache:
            raw_bgr = cv2.imread(str(case.image_path), cv2.IMREAD_COLOR)
            if raw_bgr is None:
                raise FileNotFoundError(f"Missing image: {case.image_path}")
            clean_bgr = extract_clean_gameplay_bgr(
                raw_bgr, crop_browser_chrome=case.crop_browser_chrome
            )
            canvas_cache[cache_key] = resize_to_1280_canvas(clean_bgr)

        crop_bgr = crop_normalized_region(canvas_cache[cache_key], case.normalized_box)
        cropped_images[case.region_id] = crop_bgr
        cv2.imwrite(str(crops_dir / f"{case.region_id}.png"), crop_bgr)

    print(f"Saved {len(cropped_images)} HUD crops to {crops_dir}.")
    if args.save_crops_only:
        return 0

    rss_before_mb = current_process_rss_megabytes()
    init_started = time.perf_counter()
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]
    except ImportError:
        from rapidocr import RapidOCR  # type: ignore[import-not-found]

    ocr_engine = RapidOCR()
    cold_init_milliseconds = (time.perf_counter() - init_started) * 1000.0
    rss_after_init_mb = current_process_rss_megabytes()

    # Warm up ONNX Runtime thread pool once
    first_crop = next(iter(cropped_images.values()))
    ocr_engine(first_crop, use_det=False, use_cls=False, use_rec=True)
    ocr_engine(first_crop, use_det=True, use_cls=False, use_rec=True)

    modes = [
        ("rec_only_raw", False, 1),
        ("rec_only_2x", False, 2),
        ("det_plus_rec_2x", True, 2),
    ]

    report_lines = [
        f"# Task 009 Step 9a.3 — Local RapidOCR HUD Crop Benchmark ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})",
        "",
        f"- **Cold engine init:** `{cold_init_milliseconds:.1f} ms`",
        f"- **Process RSS before / after init:** `{rss_before_mb:.1f} MB` → `{rss_after_init_mb:.1f} MB` (delta `+{max(0.0, rss_after_init_mb - rss_before_mb):.1f} MB`)",
        f"- **Warm iterations per HUD box:** `{args.iterations}` (on 1280px gameplay canvas)",
        "",
        "## 1. Mode Summary",
        "",
        "| Mode | `use_det` | Upscale | Exact Match | Median Latency / Box | p95 Latency / Box | 4-Box Tick Total |",
        "|---|:---:|---:|---:|---:|---:|---:|",
    ]

    detail_sections: list[str] = ["", "## 2. Per-Region Accuracy & Latency Breakdown", ""]

    for mode_name, use_det_flag, scale_factor in modes:
        exact_matches = 0
        box_medians: list[float] = []
        box_p95s: list[float] = []
        detail_sections.append(
            f"### `{mode_name}` (`use_det={use_det_flag}`, `{scale_factor}x`)"
        )
        detail_sections.append(
            "| Region | Game | Crop px | Expected | Raw OCR | Extracted | Match | Median ms |"
        )
        detail_sections.append("|---|---|---|---|---|---|:---:|---:|")

        for case in cases:
            base_crop = cropped_images[case.region_id]
            if scale_factor > 1:
                prepared = cv2.resize(
                    base_crop,
                    (base_crop.shape[1] * scale_factor, base_crop.shape[0] * scale_factor),
                    interpolation=cv2.INTER_CUBIC,
                )
            else:
                prepared = base_crop

            latencies_ms: list[float] = []
            last_raw_text = ""
            for _ in range(args.iterations):
                call_started = time.perf_counter()
                raw_out = ocr_engine(
                    prepared, use_det=use_det_flag, use_cls=False, use_rec=True
                )
                latencies_ms.append((time.perf_counter() - call_started) * 1000.0)
                last_raw_text = extract_rapidocr_text(raw_out)

            extracted = normalize_extracted_value(last_raw_text, case.extraction_regex)
            matched = extracted == case.expected_value
            if matched:
                exact_matches += 1

            median_ms = statistics.median(latencies_ms)
            sorted_ms = sorted(latencies_ms)
            p95_ms = sorted_ms[min(len(sorted_ms) - 1, int(len(sorted_ms) * 0.95))]
            box_medians.append(median_ms)
            box_p95s.append(p95_ms)

            crop_dims = f"{base_crop.shape[1]}x{base_crop.shape[0]}"
            status_icon = "✅" if matched else "❌"
            detail_sections.append(
                f"| `{case.region_id}` | {case.game_name} | `{crop_dims}` | `{case.expected_value}` "
                f"| `{last_raw_text}` | `{extracted}` | {status_icon} | {median_ms:.2f} ms |"
            )

        overall_median = statistics.median(box_medians)
        overall_p95 = statistics.median(box_p95s)
        four_box_total = overall_median * 4.0
        report_lines.append(
            f"| **`{mode_name}`** | `{use_det_flag}` | `{scale_factor}x` "
            f"| **{exact_matches}/{len(cases)}** | **{overall_median:.2f} ms** "
            f"| {overall_p95:.2f} ms | {four_box_total:.1f} ms |"
        )
        detail_sections.append("")
        print(
            f"[{mode_name}] accuracy={exact_matches}/{len(cases)} | "
            f"median={overall_median:.2f} ms/box | 4-box tick={four_box_total:.1f} ms",
            flush=True,
        )

    rss_peak_mb = current_process_rss_megabytes()
    report_lines.insert(
        5, f"- **Process RSS after benchmark:** `{rss_peak_mb:.1f} MB`"
    )
    full_markdown = "\n".join(report_lines + detail_sections)

    timestamp_slug = datetime.now().strftime("%Y%m%d-%H%M%S")
    report_path = CAPTURES_DIR / f"hud-ocr-bench-{timestamp_slug}.md"
    report_path.write_text(full_markdown, encoding="utf-8")
    print(f"\nSaved HUD OCR benchmark report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
