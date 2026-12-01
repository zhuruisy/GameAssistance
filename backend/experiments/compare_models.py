"""Send the same screenshots to several OpenAI models and compare the replies.

Task 005: round 1 picks the model for commentary, and round 2 reuses this
script with other sizes and detail levels.

Each combination of image, size, detail, prompt and model is sent exactly
once. Sending the same image again would hit OpenAI's prompt cache and look
faster than real use, where every frame is new. Before the image calls, each
model gets one text-only request per prompt. That warms up the connection
without caching any image, and its token count is subtracted from the image
calls to show what the image itself costs.

Run from the repository root:

    uv --directory backend run python -m experiments.compare_models
    uv --directory backend run python -m experiments.compare_models --models gpt-6-luna --prompts comment

The report is written to backend/captures/compare-<time>.md.
"""

import argparse
import io
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import get_args

import cv2
import openai

from app.capture import CAPTURES_DIR
from app.config import load_settings
from app.encode import DEFAULT_MAX_SIDE, encode_jpeg
from app.engines.openai_responses import (
    VISION_DEVELOPER_PROMPT,
    VISION_USER_TEXT,
    EngineError,
    ImageDetail,
    ReasoningEffort,
    ReplyResult,
    ask_once,
    create_client,
    default_effort_for,
)

MODELS = ["gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6.2-astra"]

# Two shop frames and one frame with an item's tooltip open.
IMAGES = ["20261130-032042.png", "20261130-032100.png", "20261130-032330.png"]

# Each prompt is (developer prompt, user text).
PROMPTS = {
    "describe": (
        "你在看玩家玩《The Bazaar》的截图。请用中文客观描述画面，不要评论。"
        "先说现在处在什么阶段（例如商店、战斗、选择事件），"
        "再逐个列出画面上能看到的数字和它们的含义（例如血量、金币、收入、价格），"
        "最后简单描述卡牌的样子。"
        "画面上写了的物品名字和说明照原文读出；没写的只描述卡图，不要猜测或编造物品名。",
        "描述这张截图。",
    ),
    "comment": (VISION_DEVELOPER_PROMPT, VISION_USER_TEXT),
}

# US dollars per million tokens: (input, cached input, output), standard tier,
# from https://developers.openai.com/api/docs/pricing on 2026-11-30.
PRICES = {
    "gpt-6.2-astra": (8.00, 0.40, 40.00),
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "gpt-6-luna": (0.10, 0.01, 0.50),
}


@dataclass
class Call:
    """One request in the comparison, and what came back."""

    model: str
    effort: ReasoningEffort
    prompt: str
    image: str | None = None  # None means a text-only baseline call
    max_side: int | None = None
    detail: ImageDetail = "high"
    jpeg: bytes | None = field(default=None, repr=False)
    result: ReplyResult | None = None
    error: str | None = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Send the same screenshots to several OpenAI models."
    )
    parser.add_argument("--models", nargs="+", default=MODELS)
    parser.add_argument(
        "--images",
        nargs="+",
        type=Path,
        default=[CAPTURES_DIR / name for name in IMAGES],
        help="image files; relative paths start from backend/",
    )
    parser.add_argument("--sizes", nargs="+", type=int, default=[DEFAULT_MAX_SIDE])
    parser.add_argument(
        "--details", nargs="+", choices=get_args(ImageDetail), default=["high"]
    )
    parser.add_argument(
        "--prompts", nargs="+", choices=list(PROMPTS), default=list(PROMPTS)
    )
    return parser.parse_args()


def estimate_cost(model: str, result: ReplyResult) -> float | None:
    """Dollars for one call at list price. Ignores any cache-write surcharge."""
    if model not in PRICES:
        return None
    input_price, cached_price, output_price = PRICES[model]
    uncached = result.input_tokens - result.cached_tokens
    return (
        uncached * input_price
        + result.cached_tokens * cached_price
        + result.output_tokens * output_price
    ) / 1_000_000


def run_call(client: openai.OpenAI, call: Call) -> None:
    """Send one request and store its result or error on ``call``."""
    developer_prompt, user_text = PROMPTS[call.prompt]
    try:
        call.result = ask_once(
            client,
            model=call.model,
            developer_prompt=developer_prompt,
            user_text=user_text,
            image_bytes=call.jpeg,
            detail=call.detail,
            effort=call.effort,
        )
    except (EngineError, openai.OpenAIError) as err:
        # One failing model (for example a name the account cannot use)
        # should not stop the rest of the comparison.
        call.error = f"{type(err).__name__}: {err}"


def describe_call(call: Call) -> str:
    what = (
        f"{Path(call.image).stem} {call.max_side}px {call.detail}"
        if call.image
        else "text only"
    )
    return f"{call.model} ({call.effort}) {call.prompt}, {what}"


def print_progress(call: Call, index: int, total: int) -> None:
    print(f"[{index:>2}/{total}] {describe_call(call)}")
    if call.result is None:
        print(f"        ERROR {call.error}")
        return
    r = call.result
    ttft = f"{r.ttft_s:.2f}" if r.ttft_s is not None else "n/a"
    preview = r.text.replace("\n", " ")[:50]
    print(
        f"        TTFT {ttft} s, total {r.total_s:.2f} s, {r.input_tokens} in "
        f"(cached {r.cached_tokens}), {r.output_tokens} out "
        f"({r.reasoning_tokens} reasoning): {preview}"
    )


def number(value: float | int | None, digits: int = 2) -> str:
    """Format a table cell, with a dash for a missing value."""
    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def write_report(
    args: argparse.Namespace, baselines: list[Call], image_calls: list[Call]
) -> tuple[Path, float]:
    """Write the Markdown report and return its path and the total cost."""
    baseline_tokens = {
        (c.model, c.prompt): c.result.input_tokens for c in baselines if c.result
    }
    total_cost = sum(
        estimate_cost(c.model, c.result) or 0.0
        for c in baselines + image_calls
        if c.result
    )

    lines = [
        f"# Model comparison, {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"Sizes {args.sizes}, detail {args.details}, prompts {args.prompts}.",
        f"Estimated cost of the whole run: ${total_cost:.4f}.",
        "",
        "Image tokens are the input tokens minus those of the text-only call",
        "with the same model and prompt. Costs are estimates from list prices.",
        "",
        "## Text-only calls",
        "",
        "| model | effort | prompt | in | out | reasoning | TTFT s | total s |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for c in baselines:
        r = c.result
        if r is None:
            lines.append(f"| {c.model} | {c.effort} | {c.prompt} | error | | | | |")
            continue
        lines.append(
            f"| {c.model} | {c.effort} | {c.prompt} | {r.input_tokens} "
            f"| {r.output_tokens} | {r.reasoning_tokens} "
            f"| {number(r.ttft_s)} | {number(r.total_s)} |"
        )

    lines += [
        "",
        "## Image calls",
        "",
        "| image | size | detail | prompt | model | effort | JPEG KB "
        "| image tok | cached | out | reasoning | TTFT s | total s | cost $ |",
        "|---|---:|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for c in image_calls:
        start = (
            f"| {Path(c.image or '').stem} | {c.max_side} | {c.detail} | {c.prompt} "
            f"| {c.model} | {c.effort} | {len(c.jpeg or b'') / 1024:.0f} "
        )
        r = c.result
        if r is None:
            lines.append(start + "| error | | | | | | | |")
            continue
        base = baseline_tokens.get((c.model, c.prompt))
        image_tokens = r.input_tokens - base if base is not None else None
        lines.append(
            start
            + f"| {number(image_tokens)} | {r.cached_tokens} | {r.output_tokens} "
            f"| {r.reasoning_tokens} | {number(r.ttft_s)} | {number(r.total_s)} "
            f"| {number(estimate_cost(c.model, r), 4)} |"
        )

    lines += ["", "## Replies", ""]
    heading = None
    for c in image_calls:
        # image_calls is ordered image -> size -> detail -> prompt -> model,
        # so a new heading starts whenever anything but the model changes.
        this_heading = f"### {c.image}, {c.max_side} px, detail {c.detail}, {c.prompt}"
        if this_heading != heading:
            lines += [this_heading, ""]
            heading = this_heading
        body = c.result.text if c.result else f"ERROR {c.error}"
        lines += [f"**{c.model}** ({c.effort})", ""]
        lines += [f"> {line}" for line in (body.splitlines() or ["(empty)"])]
        lines.append("")

    path = CAPTURES_DIR / f"compare-{time.strftime('%Y%m%d-%H%M%S')}.md"
    # Without an explicit encoding, Windows writes text files in the system
    # code page, which cannot hold Chinese.
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path, total_cost


def main() -> None:
    # Same reason as in app.engines.openai_responses: UTF-8 even when the
    # output goes to a pipe or a file.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()

    # Shrink every image before the first request, so a bad path stops the
    # run before it spends anything.
    frames: list[tuple[str, int, bytes]] = []
    for path in args.images:
        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if image is None:
            raise SystemExit(f"Could not read an image from {path}")
        for max_side in args.sizes:
            frames.append((path.name, max_side, encode_jpeg(image, max_side=max_side)))

    baselines = [
        Call(model=model, effort=default_effort_for(model), prompt=prompt)
        for model in args.models
        for prompt in args.prompts
    ]
    image_calls = [
        Call(
            model=model,
            effort=default_effort_for(model),
            prompt=prompt,
            image=name,
            max_side=max_side,
            detail=detail,
            jpeg=jpeg,
        )
        for name, max_side, jpeg in frames
        for detail in args.details
        for prompt in args.prompts
        for model in args.models
    ]

    settings = load_settings()
    client = create_client(settings.openai_api_key.get_secret_value())

    all_calls = baselines + image_calls
    print(f"{len(baselines)} text-only calls, then {len(image_calls)} image calls.")
    for index, call in enumerate(all_calls, start=1):
        run_call(client, call)
        print_progress(call, index, len(all_calls))

    report, total_cost = write_report(args, baselines, image_calls)
    print(f"\nEstimated cost: ${total_cost:.4f}")
    print(f"Report: {report}")


if __name__ == "__main__":
    main()
