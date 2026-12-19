"""Gemini-native benchmark for image resolution tiers, JPEG sizes and model roles.

Unlike ``compare_models.py`` (which grew out of the OpenAI round-1 script and
sends text-only baseline calls to infer image tokens), this script is built
specifically for the Gemini engine:

- Reads ``image_tokens`` directly from Gemini's ``usage_metadata`` (no wasted
  text-only calls that can make Gemini 4 hallucinate a missing screenshot).
- Separates ``thinking`` tokens from visible ``text out`` tokens in the report.
- Compares Gemini's ``media_resolution`` tiers (low / medium / high /
  ultra_high) alongside local JPEG ``max_side`` sizes.
- Tests real assistant roles on our chosen Gemini 4 pair:
  ``gemini-4-hydrogen`` (everyday companion) and ``gemini-4-neon`` (complex
  analysis).

Run from the repository root:

    uv --directory backend run python -m experiments.bench_gemini_vision --dry-run
    uv --directory backend run python -m experiments.bench_gemini_vision
    uv --directory backend run python -m experiments.bench_gemini_vision --models gemini-4-hydrogen --tasks companion --resolutions low medium high
    uv --directory backend run python -m experiments.bench_gemini_vision --models gemini-4-neon --tasks analyze --images captures/20261130-032351.png --resolutions low medium high ultra_high

Reports are saved to ``backend/captures/gemini-vision-<time>.md``.
"""

import argparse
import asyncio
import io
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import get_args

import cv2

from app.capture import CAPTURES_DIR
from app.config import load_settings
from app.encode import DEFAULT_MAX_SIDE, encode_jpeg
from app.engines import EngineError, EngineRequest, ReplyResult, collect_stream
from app.engines import gemini
from app.engines.gemini import GeminiEngine

DEFAULT_MODELS = ["gemini-4-hydrogen", "gemini-4-neon"]
DEFAULT_RESOLUTIONS = ["low", "medium", "high", "ultra_high"]
RESOLUTION_CHOICES = [*get_args(gemini.MediaResolution), "default"]
THINKING_CHOICES = list(get_args(gemini.ThinkingLevel))

# Three representative screenshots of The Bazaar:
# - 032042: standard shop screen (no tooltip; HUD + 3 items + prices)
# - 032330: Money Tree tooltip with 13 lines of tiny enchantment text (hardest OCR)
# - 032351: Bird tooltip while Money Tree (Property) is already on the player's
#           board — tests cross-area synergy understanding and advice
DEFAULT_IMAGES = [
    "20261130-032042.png",
    "20261130-032330.png",
    "20261130-032351.png",
]

# Each task is (system_prompt, user_text).
TASKS: dict[str, tuple[str, str]] = {
    "read": (
        "你在帮开发者评估截图识别精度。请用中文简洁、客观地按三部分列出画面信息，不要评论：\n"
        "1. 阶段：当前是商店、战斗还是事件选择。\n"
        "2. 关键数字：血量、金币、收入、天数、声望、商店刷新价、每张待售卡牌的价格/数值，以及场上已有物品。\n"
        "3. 弹窗文字：如果画面有物品弹窗，逐字抄出物品名、标签、冷却、主效果，以及底部全部附魔小字；"
        "没有弹窗则写“无弹窗”，只简述卡图。\n"
        "画面上没写的物品名不要猜测或编造。",
        "请按格式读出这张《The Bazaar》截图里的信息。",
    ),
    "companion": (
        "你是坐在旁边一起看朋友玩《The Bazaar》的陪玩伙伴。"
        "请用自然的中文口语说 1 到 2 句话，像真朋友一样给个反应、吐槽或一句实用提醒，不要机械复述画面。"
        "如果画面里没有写出物品名，只说卡图样子或标价，绝不猜测或编造物品名。",
        "看看现在这个画面，顺口聊一句。",
    ),
    "analyze": (
        "你是熟悉《The Bazaar》策略的陪玩搭档，玩家现在主动向你求助。"
        "请先确认画面里的金币、场上已有物品，以及正在查看的卡牌/弹窗效果（注意物品标签之间的联动，如地产、伙伴等），"
        "再用 3 到 5 句中文给出明确的操作建议和理由。"
        "只依据画面中能看到的信息，没显示的物品名不要编造。",
        "我现在这一步该怎么选？买不买、或者怎么配合场上已有的东西？",
    ),
}

# US dollars per million tokens: (input, cached input, output including thinking).
# Source: https://aistudio.google.com/docs/pricing (checked 2026-12-02).
PRICES: dict[str, tuple[float, float, float]] = {
    "gemini-4-carbon": (4.00, 0.20, 20.00),
    "gemini-4-argon": (4.00, 0.20, 20.00),
    "gemini-4-neon": (3.00, 0.15, 15.00),
    "gemini-helium": (1.50, 0.075, 7.50),
    "gemini-4-helium": (1.50, 0.075, 7.50),
    "gemini-4-hydrogen": (1.50, 0.075, 7.50),
    "gemini-3.8-flash": (0.75, 0.075, 3.75),
    "gemini-3.6-flash": (0.75, 0.075, 3.75),
    "gemini-3.5-flash-lite": (0.30, 0.03, 2.50),
    "gemini-3.1-flash-lite": (0.25, 0.025, 1.50),
}

# Reference cadence for estimating hourly commentary spend (1 call every 15 s).
HOURLY_CADENCE_SECONDS = 15


@dataclass
class RunItem:
    """One planned Gemini vision request and its outcome."""

    model: str
    thinking: gemini.ThinkingLevel
    task: str
    image_name: str
    max_side: int
    resolution: str  # "low" | "medium" | "high" | "ultra_high" | "default"
    jpeg: bytes = field(repr=False)
    result: ReplyResult | None = None
    error: str | None = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uv --directory backend run python -m experiments.bench_gemini_vision",
        description="Benchmark Gemini media_resolution tiers, JPEG sizes and assistant roles.",
    )
    parser.add_argument("--models", nargs="+", default=DEFAULT_MODELS)
    parser.add_argument(
        "--resolutions",
        nargs="+",
        choices=RESOLUTION_CHOICES,
        default=DEFAULT_RESOLUTIONS,
        help="Gemini media_resolution tiers to test (default: low medium high ultra_high)",
    )
    parser.add_argument(
        "--sizes",
        nargs="+",
        type=int,
        default=[DEFAULT_MAX_SIDE],
        help=f"JPEG max_side pixel limits (default: {DEFAULT_MAX_SIDE})",
    )
    parser.add_argument(
        "--tasks",
        nargs="+",
        choices=list(TASKS),
        default=["read"],
        help="prompt tasks to run (default: read)",
    )
    parser.add_argument(
        "--images",
        nargs="+",
        type=Path,
        default=[CAPTURES_DIR / name for name in DEFAULT_IMAGES],
        help="image paths; relative paths start from backend/",
    )
    parser.add_argument(
        "--thinking",
        choices=THINKING_CHOICES,
        help="override thinking level for all models (default: each model's lowest)",
    )
    parser.add_argument(
        "--tag",
        default="",
        help="optional short label appended to the report filename",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the planned calls and JPEG sizes without calling the API",
    )
    return parser.parse_args()


def estimate_cost(model: str, result: ReplyResult) -> float | None:
    """Return estimated USD cost for one call at list price."""
    if model not in PRICES:
        return None
    input_price, cached_price, output_price = PRICES[model]
    uncached = max(0, result.input_tokens - result.cached_tokens)
    return (
        uncached * input_price
        + result.cached_tokens * cached_price
        + result.output_tokens * output_price
    ) / 1_000_000


def fmt_num(value: float | int | None, digits: int = 2) -> str:
    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def describe_item(item: RunItem) -> str:
    kb = len(item.jpeg) / 1024
    return (
        f"{item.model} (think={item.thinking}) | {item.task} | "
        f"{Path(item.image_name).stem} {item.max_side}px ({kb:.0f} KB) | res={item.resolution}"
    )


async def run_item(engine: GeminiEngine, item: RunItem) -> None:
    """Send one image request through ``GeminiEngine`` and store result or error."""
    system_prompt, user_text = TASKS[item.task]
    engine.fast_model = item.model
    engine.fast_thinking = item.thinking
    engine.fast_resolution = (
        None if item.resolution == "default" else item.resolution  # type: ignore[assignment]
    )
    request = EngineRequest(
        instructions=system_prompt,
        text=user_text,
        images=[item.jpeg],
        tier="fast",
    )
    try:
        item.result = await collect_stream(engine.stream(request))
    except EngineError as err:
        item.error = str(err)


async def run_all(api_key: str, items: list[RunItem]) -> None:
    """Run all planned benchmark items over one shared async ``GeminiEngine``."""
    engine = GeminiEngine(api_key)
    try:
        for index, item in enumerate(items, start=1):
            await run_item(engine, item)
            print_progress(item, index, len(items))
    finally:
        await engine.aclose()


def print_progress(item: RunItem, index: int, total: int) -> None:
    print(f"[{index:>2}/{total}] {describe_item(item)}")
    if item.result is None:
        print(f"        ERROR: {item.error}")
        return
    r = item.result
    text_out = r.output_tokens - r.reasoning_tokens
    cost = estimate_cost(item.model, r)
    cost_str = f"${cost:.4f}" if cost is not None else "n/a"
    preview = r.text.replace("\n", " ")[:60]
    print(
        f"        TTFT {fmt_num(r.ttft_s)}s, total {r.total_s:.2f}s | "
        f"img {r.image_tokens} tok, think {r.reasoning_tokens}, text {text_out} | "
        f"{cost_str} | {preview}"
    )


def build_summary_rows(items: list[RunItem]) -> list[str]:
    """Group succeeded calls by (model, task, size, resolution) and average metrics."""
    groups: dict[tuple[str, str, int, str], list[RunItem]] = defaultdict(list)
    for item in items:
        if item.result is not None:
            groups[(item.model, item.task, item.max_side, item.resolution)].append(item)

    calls_per_hour = 3600 / HOURLY_CADENCE_SECONDS
    rows: list[str] = []
    for (model, task, max_side, resolution), group in groups.items():
        results = [item.result for item in group if item.result is not None]
        n = len(results)
        avg_img = sum(r.image_tokens for r in results) / n
        avg_think = sum(r.reasoning_tokens for r in results) / n
        avg_text_out = sum(r.output_tokens - r.reasoning_tokens for r in results) / n
        ttfts = [r.ttft_s for r in results if r.ttft_s is not None]
        avg_ttft = sum(ttfts) / len(ttfts) if ttfts else None
        avg_total = sum(r.total_s for r in results) / n
        costs = [c for r in results if (c := estimate_cost(model, r)) is not None]
        avg_cost = sum(costs) / len(costs) if costs else None
        hourly = avg_cost * calls_per_hour if avg_cost is not None else None
        rows.append(
            f"| {model} | {task} | {max_side} | {resolution} | {n} "
            f"| {avg_img:.0f} | {avg_think:.0f} | {avg_text_out:.0f} "
            f"| {fmt_num(avg_ttft)} | {avg_total:.2f} "
            f"| {fmt_num(avg_cost, 4)} | {fmt_num(hourly, 2)} |"
        )
    return rows


def write_report(args: argparse.Namespace, items: list[RunItem]) -> Path:
    """Write a structured Markdown benchmark report to backend/captures/."""
    total_cost = sum(
        estimate_cost(item.model, item.result) or 0.0
        for item in items
        if item.result is not None
    )
    unpriced = sorted(
        {item.model for item in items if item.result is not None and item.model not in PRICES}
    )
    cost_line = f"${total_cost:.4f}"
    if unpriced:
        cost_line += f" (excluding unpriced: {', '.join(unpriced)})"

    thinking_desc = args.thinking or "model lowest"
    lines = [
        f"# Gemini vision benchmark, {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"- Models: {', '.join(args.models)}",
        f"- Resolutions: {', '.join(args.resolutions)}",
        f"- JPEG sizes (`max_side`): {', '.join(str(s) for s in args.sizes)}",
        f"- Tasks: {', '.join(args.tasks)}",
        f"- Thinking level: {thinking_desc}",
        f"- Total estimated cost: {cost_line}",
        "",
        "Image tokens are read directly from Gemini's `usage_metadata.prompt_tokens_details`.",
        "`think tok` and `text out` are split out; both are billed at the output token rate.",
        f"`$/hr @{HOURLY_CADENCE_SECONDS}s` assumes one call every {HOURLY_CADENCE_SECONDS} seconds "
        f"({3600 // HOURLY_CADENCE_SECONDS} calls/hour).",
        "",
        "## Summary by configuration",
        "",
        "| model | task | size | resolution | calls | avg img tok | avg think | avg text out "
        f"| avg TTFT s | avg total s | avg $/call | $/hr @{HOURLY_CADENCE_SECONDS}s |",
        "|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        *build_summary_rows(items),
        "",
        "## Per-call metrics",
        "",
        "| image | size | KB | resolution | task | model | think lvl "
        "| img tok | text in | cached | think tok | text out | TTFT s | total s | cost $ |",
        "|---|---:|---:|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for item in items:
        prefix = (
            f"| {Path(item.image_name).stem} | {item.max_side} | {len(item.jpeg) / 1024:.0f} "
            f"| {item.resolution} | {item.task} | {item.model} | {item.thinking} "
        )
        r = item.result
        if r is None:
            lines.append(prefix + "| error | | | | | | | |")
            continue
        text_in = max(0, r.input_tokens - r.image_tokens)
        text_out = max(0, r.output_tokens - r.reasoning_tokens)
        cost = estimate_cost(item.model, r)
        lines.append(
            prefix
            + f"| {r.image_tokens} | {text_in} | {r.cached_tokens} "
            f"| {r.reasoning_tokens} | {text_out} | {fmt_num(r.ttft_s)} "
            f"| {r.total_s:.2f} | {fmt_num(cost, 4)} |"
        )

    lines += ["", "## Replies", ""]
    # Group replies by (image, task, model, size) so resolutions sit side-by-side.
    grouped: dict[tuple[str, str, str, int], list[RunItem]] = defaultdict(list)
    for item in items:
        grouped[(item.image_name, item.task, item.model, item.max_side)].append(item)

    for (image_name, task, model, max_side), group in grouped.items():
        lines += [f"### {image_name} | {task} | {model} | {max_side} px", ""]
        for item in group:
            r = item.result
            if r is None:
                lines += [f"**resolution: `{item.resolution}`** (ERROR)", "", f"> {item.error}", ""]
                continue
            text_out = max(0, r.output_tokens - r.reasoning_tokens)
            lines += [
                f"**resolution: `{item.resolution}`** "
                f"(img {r.image_tokens} tok, think {r.reasoning_tokens}, text {text_out}, "
                f"TTFT {fmt_num(r.ttft_s)}s, total {r.total_s:.2f}s)",
                "",
            ]
            lines += [f"> {line}" for line in (r.text.splitlines() or ["(empty)"])]
            lines.append("")

    tag_part = f"-{args.tag}" if args.tag else ""
    report_path = CAPTURES_DIR / f"gemini-vision-{time.strftime('%Y%m%d-%H%M%S')}{tag_part}.md"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def main() -> None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()

    # Pre-encode all (image, size) combinations up front so bad paths fail
    # before any API call is sent.
    encoded: list[tuple[str, int, bytes]] = []
    for path in args.images:
        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if image is None:
            raise SystemExit(f"Could not read image: {path}")
        for max_side in args.sizes:
            encoded.append((path.name, max_side, encode_jpeg(image, max_side=max_side)))

    # Order: image -> size -> task -> model -> resolution.
    items = [
        RunItem(
            model=model,
            thinking=args.thinking or gemini.default_thinking_for(model),
            task=task,
            image_name=image_name,
            max_side=max_side,
            resolution=resolution,
            jpeg=jpeg,
        )
        for image_name, max_side, jpeg in encoded
        for task in args.tasks
        for model in args.models
        for resolution in args.resolutions
    ]

    print(f"Planned {len(items)} Gemini vision calls.")
    if args.dry_run:
        for index, item in enumerate(items, start=1):
            print(f"  [{index:>2}/{len(items)}] {describe_item(item)}")
        return

    settings = load_settings()
    try:
        api_key = gemini.api_key_from(settings)
    except EngineError as err:
        raise SystemExit(str(err))

    asyncio.run(run_all(api_key, items))

    report_path = write_report(args, items)
    total_cost = sum(
        estimate_cost(item.model, item.result) or 0.0
        for item in items
        if item.result is not None
    )
    print(f"\nEstimated total cost: ${total_cost:.4f}")
    print(f"Report: {report_path}")


if __name__ == "__main__":
    main()
