"""CLI runner for the multi-role Gemini benchmark suite.

Run from the repository root::

    uv --directory backend run python -m experiments.role_bench --dry-run
    uv --directory backend run python -m experiments.role_bench
    uv --directory backend run python -m experiments.role_bench --max-parallel-models 3
    uv --directory backend run python -m experiments.role_bench --models decision-1 decision-2 helium-minimal neon-low --tasks routing grounding
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import cv2
from google import genai

from app.capture import CAPTURES_DIR
from app.config import load_settings
from app.encode import DEFAULT_MAX_SIDE, encode_jpeg
from app.engines import EngineError, gemini
from experiments.role_bench.models import (
    DEFAULT_MODEL_IDS,
    MODEL_SPECS,
    CallOutcome,
    ModelSpec,
    eval_closed_questions,
    eval_json_schema,
    eval_text_stream,
)
from experiments.role_bench.report import write_reports
from experiments.role_bench.scoring import score_all
from experiments.role_bench.tasks import (
    ALL_TASKS,
    DECISION_COMPATIBLE_TASKS,
    EXTRACT_CASES,
    EXTRACT_RESOLUTION,
    EXTRACT_SYSTEM_PROMPT,
    GEN_CASES,
    GEN_RESOLUTION,
    GROUNDING_CASES,
    GROUNDING_RESOLUTION,
    GROUNDING_SYSTEM_PREAMBLE,
    ROUTING_CASES,
    ROUTING_QUESTIONS,
    ROUTING_RESOLUTION,
    ROUTING_SYSTEM_PREAMBLE,
    TEMPORAL_CASES,
    TEMPORAL_RESOLUTION,
    TEMPORAL_SYSTEM_PREAMBLE,
    StateExtractOutput,
    TaskName,
)


@dataclass(frozen=True)
class PlannedCall:
    """One scheduled (model, task, case) unit of work."""

    model_spec_id: str
    task: TaskName
    case_id: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uv --directory backend run python -m experiments.role_bench",
        description="Run the 5-task multi-role benchmark across Decision models and Gemini LLMs.",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        choices=DEFAULT_MODEL_IDS,
        default=DEFAULT_MODEL_IDS,
        help="models to evaluate (default: all 8)",
    )
    parser.add_argument(
        "--tasks",
        nargs="+",
        choices=ALL_TASKS,
        default=ALL_TASKS,
        help="tasks to run (default: all 5)",
    )
    parser.add_argument(
        "--size",
        type=int,
        default=DEFAULT_MAX_SIDE,
        help=f"JPEG max_side pixel limit (default: {DEFAULT_MAX_SIDE})",
    )
    parser.add_argument(
        "--max-parallel-models",
        type=int,
        default=1,
        help="number of distinct model endpoints to run concurrently (default: 1)",
    )
    parser.add_argument(
        "--tag",
        default="",
        help="optional short label appended to the report filename",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the execution plan without calling any API",
    )
    return parser.parse_args()


def build_plan(model_ids: list[str], tasks: list[TaskName]) -> list[PlannedCall]:
    """Expand selected models and tasks into concrete calls, skipping N/A combinations."""
    cases_by_task: dict[TaskName, list[str]] = {
        "routing": [c.id for c in ROUTING_CASES],
        "grounding": [c.id for c in GROUNDING_CASES],
        "temporal_diff": [c.id for c in TEMPORAL_CASES],
        "state_extract": [c.id for c in EXTRACT_CASES],
        "assistant_gen": [c.id for c in GEN_CASES],
    }
    plan: list[PlannedCall] = []
    for mid in model_ids:
        spec = MODEL_SPECS[mid]
        for task in tasks:
            if spec.kind == "decision" and task not in DECISION_COMPATIBLE_TASKS:
                continue
            for cid in cases_by_task[task]:
                plan.append(PlannedCall(model_spec_id=mid, task=task, case_id=cid))
    return plan


def preload_images(tasks: list[TaskName], max_side: int) -> dict[str, bytes]:
    """Encode every unique screenshot required by the selected tasks once up front."""
    needed: set[str] = set()
    if "routing" in tasks:
        needed.update(c.image_name for c in ROUTING_CASES)
    if "grounding" in tasks:
        needed.update(c.image_name for c in GROUNDING_CASES)
    if "temporal_diff" in tasks:
        for c in TEMPORAL_CASES:
            needed.add(c.before_image)
            needed.add(c.after_image)
    if "state_extract" in tasks:
        needed.update(c.image_name for c in EXTRACT_CASES)
    if "assistant_gen" in tasks:
        needed.update(c.image_name for c in GEN_CASES)

    encoded: dict[str, bytes] = {}
    for name in sorted(needed):
        path = CAPTURES_DIR / name
        img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if img is None:
            raise SystemExit(f"Could not read required screenshot: {path}")
        encoded[name] = encode_jpeg(img, max_side=max_side)
    return encoded


async def execute_one(
    client: genai.Client,
    call: PlannedCall,
    images: dict[str, bytes],
) -> CallOutcome:
    """Dispatch one planned call to the appropriate runner."""
    spec: ModelSpec = MODEL_SPECS[call.model_spec_id]

    if call.task == "routing":
        case = next(c for c in ROUTING_CASES if c.id == call.case_id)
        context_json = json.dumps(
            {
                "cached_game_state": case.cached_game_state,
                "assistant_memory": case.assistant_memory,
            },
            ensure_ascii=False,
            indent=2,
        )
        blocks: list[tuple[str, Any]] = [
            (
                "text",
                "以下是助手本地缓存（可能已过期或与画面矛盾，请以截图为准）：\n"
                + context_json,
            ),
            ("image", images[case.image_name]),
        ]
        return await eval_closed_questions(
            client,
            spec,
            task="routing",
            case_id=case.id,
            blocks=blocks,
            questions=ROUTING_QUESTIONS,
            resolution=ROUTING_RESOLUTION,
            system_preamble=ROUTING_SYSTEM_PREAMBLE,
        )

    if call.task == "grounding":
        case = next(c for c in GROUNDING_CASES if c.id == call.case_id)
        return await eval_closed_questions(
            client,
            spec,
            task="grounding",
            case_id=case.id,
            blocks=[
                ("image", images[case.image_name]),
                ("text", "请仔细观察这张截图的画面区域、数字与弹窗，回答所有问题。"),
            ],
            questions=case.questions,
            resolution=GROUNDING_RESOLUTION,
            system_preamble=GROUNDING_SYSTEM_PREAMBLE,
        )

    if call.task == "temporal_diff":
        case = next(c for c in TEMPORAL_CASES if c.id == call.case_id)
        return await eval_closed_questions(
            client,
            spec,
            task="temporal_diff",
            case_id=case.id,
            blocks=[
                ("text", "Frame 1 (BEFORE — 变化前)："),
                ("image", images[case.before_image]),
                ("text", "Frame 2 (AFTER — 变化后)："),
                ("image", images[case.after_image]),
                ("text", "请对比 BEFORE 和 AFTER 两帧之间的游戏状态变化，回答所有问题。"),
            ],
            questions=case.questions,
            resolution=TEMPORAL_RESOLUTION,
            system_preamble=TEMPORAL_SYSTEM_PREAMBLE,
        )

    if call.task == "state_extract":
        case = next(c for c in EXTRACT_CASES if c.id == call.case_id)
        return await eval_json_schema(
            client,
            spec,
            task="state_extract",
            case_id=case.id,
            blocks=[
                ("image", images[case.image_name]),
                ("text", "提取这张《The Bazaar》截图的结构化游戏状态 JSON。"),
            ],
            schema_cls=StateExtractOutput,
            resolution=EXTRACT_RESOLUTION,
            system_instruction=EXTRACT_SYSTEM_PROMPT,
        )

    if call.task == "assistant_gen":
        case = next(c for c in GEN_CASES if c.id == call.case_id)
        return await eval_text_stream(
            client,
            spec,
            task="assistant_gen",
            case_id=case.id,
            system_instruction=case.system_instruction,
            history=case.history,
            blocks=[
                ("image", images[case.image_name]),
                ("text", case.user_text),
            ],
            resolution=GEN_RESOLUTION,
        )

    raise ValueError(f"Unknown task: {call.task}")


async def run_suite(
    api_key: str,
    plan: list[PlannedCall],
    images: dict[str, bytes],
    max_parallel_models: int,
) -> list[CallOutcome]:
    """Run all calls, keeping calls to the same backend endpoint strictly sequential."""
    lanes: dict[str, list[PlannedCall]] = defaultdict(list)
    for call in plan:
        lanes[MODEL_SPECS[call.model_spec_id].lane].append(call)

    total = len(plan)
    done_counter = 0
    outcomes_by_key: dict[tuple[str, str, str], CallOutcome] = {}
    semaphore = asyncio.Semaphore(max(1, max_parallel_models))

    client = genai.Client(api_key=api_key)
    try:

        async def run_lane(lane_calls: list[PlannedCall]) -> None:
            nonlocal done_counter
            async with semaphore:
                for call in lane_calls:
                    outcome = await execute_one(client, call, images)
                    outcomes_by_key[(call.model_spec_id, call.task, call.case_id)] = outcome
                    done_counter += 1
                    status = (
                        f"ERROR: {outcome.error[:70]}"
                        if outcome.error
                        else (
                            f"{outcome.elapsed_ms:.0f}ms | think={outcome.reasoning_tokens} "
                            f"| ${outcome.cost_usd:.5f}"
                        )
                    )
                    print(
                        f"[{done_counter:>3}/{total}] {call.model_spec_id:15} | "
                        f"{call.task:13} | {call.case_id:24} | {status}",
                        flush=True,
                    )

        await asyncio.gather(*(run_lane(calls) for calls in lanes.values()))
    finally:
        await client.aio.aclose()

    return [
        outcomes_by_key[(c.model_spec_id, c.task, c.case_id)]
        for c in plan
    ]


def main() -> None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    plan = build_plan(args.models, args.tasks)
    images = preload_images(args.tasks, args.size)

    print(
        f"Planned {len(plan)} calls across {len(args.models)} model(s), "
        f"{len(args.tasks)} task(s), {len(images)} unique screenshot(s) "
        f"(max_parallel_models={args.max_parallel_models})."
    )
    if args.dry_run:
        by_model: dict[str, int] = defaultdict(int)
        for c in plan:
            by_model[c.model_spec_id] += 1
        for mid in args.models:
            spec = MODEL_SPECS[mid]
            print(f"  - {mid:15} ({spec.kind:8}, lane={spec.lane:22}): {by_model[mid]:>2} calls")
        return

    settings = load_settings()
    try:
        api_key = gemini.api_key_from(settings)
    except EngineError as err:
        raise SystemExit(str(err))

    outcomes = asyncio.run(
        run_suite(api_key, plan, images, args.max_parallel_models)
    )
    scores = score_all(outcomes)
    md_path, json_path = write_reports(
        model_ids=args.models,
        tasks=args.tasks,
        outcomes=outcomes,
        scores=scores,
        tag=args.tag,
    )
    total_cost = sum(o.cost_usd for o in outcomes if not o.error)
    print(f"\nEstimated total spend: ${total_cost:.4f}")
    print(f"Markdown report: {md_path}")
    print(f"JSON data:       {json_path}")


if __name__ == "__main__":
    main()
