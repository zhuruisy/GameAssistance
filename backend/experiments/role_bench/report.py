"""Markdown and JSON report generator for the multi-role benchmark suite."""

from __future__ import annotations

import json
import time
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.capture import CAPTURES_DIR
from experiments.role_bench.models import MODEL_SPECS, CallOutcome
from experiments.role_bench.scoring import (
    SIM_ADVICE_CALLS_HR,
    SIM_COMPANION_CALLS_HR,
    SIM_EXTRACT_CALLS_HR,
    SIM_ROUTING_CALLS_HR,
    CaseScore,
    compute_occlusion_hallucination_rate,
    compute_routing_submetrics,
    simulate_pipelines,
)
from experiments.role_bench.tasks import (
    EXTRACT_CASES,
    GEN_CASES,
    GROUNDING_CASES,
    ROUTING_CASES,
    TEMPORAL_CASES,
    TaskName,
)


def _fmt_pct(passed: int, total: int) -> str:
    if total == 0:
        return "–"
    return f"{100.0 * passed / total:.1f}% ({passed}/{total})"


def _summarize_model_task(
    model_id: str,
    task: TaskName,
    outcomes: list[CallOutcome],
    scores: dict[tuple[str, str, str], CaseScore],
) -> dict[str, Any] | None:
    rel = [o for o in outcomes if o.model_spec_id == model_id and o.task == task]
    if not rel:
        return None
    ok = [o for o in rel if not o.error]
    sc = [scores[(model_id, task, o.case_id)] for o in rel if (model_id, task, o.case_id) in scores]
    passed = sum(s.passed for s in sc)
    total = sum(s.total for s in sc)
    avg_ms = sum(o.elapsed_ms for o in ok) / len(ok) if ok else 0.0
    ttfts = [o.ttft_ms for o in ok if o.ttft_ms is not None]
    avg_ttft_ms = sum(ttfts) / len(ttfts) if ttfts else None
    avg_cost = sum(o.cost_usd for o in ok) / len(ok) if ok else 0.0
    avg_think = sum(o.reasoning_tokens for o in ok) / len(ok) if ok else 0.0
    return {
        "calls": len(rel),
        "errors": len(rel) - len(ok),
        "passed": passed,
        "total": total,
        "acc_pct": 100.0 * passed / total if total else 0.0,
        "avg_ms": avg_ms,
        "avg_ttft_ms": avg_ttft_ms,
        "avg_cost": avg_cost,
        "avg_think": avg_think,
    }


def write_reports(
    *,
    model_ids: list[str],
    tasks: list[TaskName],
    outcomes: list[CallOutcome],
    scores: dict[tuple[str, str, str], CaseScore],
    tag: str = "",
) -> tuple[Path, Path]:
    """Write ``role-bench-<time>.md`` and ``role-bench-<time>.json`` to ``backend/captures/``."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tag_part = f"-{tag}" if tag else ""
    md_path = CAPTURES_DIR / f"role-bench-{stamp}{tag_part}.md"
    json_path = CAPTURES_DIR / f"role-bench-{stamp}{tag_part}.json"

    total_cost = sum(o.cost_usd for o in outcomes if not o.error)
    total_errors = sum(1 for o in outcomes if o.error)

    lines: list[str] = [
        f"# Multi-Role Gemini Benchmark, {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"- Models ({len(model_ids)}): {', '.join(model_ids)}",
        f"- Tasks ({len(tasks)}): {', '.join(tasks)}",
        f"- Total API calls: {len(outcomes)} (errors: {total_errors})",
        f"- Estimated total spend: ${total_cost:.4f}",
        "",
        "## 1. Executive Role Matrix (Accuracy / Avg Latency / Avg Cost)",
        "",
        "| model | routing (Dec vs LLM) | grounding (Dec vs LLM) | temporal_diff (Dec vs LLM) | state_extract (LLM) | assistant_gen (LLM) |",
        "|---|---|---|---|---|---|",
    ]

    for mid in model_ids:
        spec = MODEL_SPECS[mid]
        cells: list[str] = [f"**{spec.label}**"]
        for t in ["routing", "grounding", "temporal_diff", "state_extract", "assistant_gen"]:
            if t not in tasks:
                cells.append("–")
                continue
            stat = _summarize_model_task(mid, t, outcomes, scores)  # type: ignore[arg-type]
            if stat is None:
                cells.append("N/A (0 out)")
            else:
                cells.append(
                    f"{stat['acc_pct']:.1f}% · {stat['avg_ms'] / 1000:.2f}s · ${stat['avg_cost']:.4f}"
                )
        lines.append("| " + " | ".join(cells) + " |")

    # ------------------------------------------------------------------
    # Task 1: Routing
    # ------------------------------------------------------------------
    if "routing" in tasks:
        lines += [
            "",
            "## 2. Task 1: Watch-Loop Gatekeeper & Router (`routing`, 10 scenarios, `medium` res)",
            "",
            "| model | overall | anti-anchoring (R3+R10) | A/B flip (R5→R6) | silence (R1/4/6/9) | drift (R8) | avg think | avg latency | avg $/call | $/hr @5s (720) |",
            "|---|---:|---:|:---:|---:|:---:|---:|---:|---:|---:|",
        ]
        for mid in model_ids:
            stat = _summarize_model_task(mid, "routing", outcomes, scores)
            sub = compute_routing_submetrics(mid, outcomes, scores)
            if stat is None or sub is None:
                continue
            hourly_5s = stat["avg_cost"] * 720
            lines.append(
                f"| {MODEL_SPECS[mid].label} "
                f"| {sub.overall_pct:.1f}% ({stat['passed']}/{stat['total']}) "
                f"| {sub.anti_anchoring_pct:.0f}% "
                f"| {'PASS' if sub.ab_flip_ok else 'FAIL'} "
                f"| {sub.silence_pct:.0f}% "
                f"| {'PASS' if sub.drift_detected else 'FAIL'} "
                f"| {stat['avg_think']:.0f} "
                f"| {stat['avg_ms']:.0f} ms "
                f"| ${stat['avg_cost']:.5f} "
                f"| ${hourly_5s:.3f} |"
            )

        lines += ["", "### Routing per-scenario misses", ""]
        by_case_r: dict[str, list[CallOutcome]] = defaultdict(list)
        for o in outcomes:
            if o.task == "routing":
                by_case_r[o.case_id].append(o)
        for c in ROUTING_CASES:
            group = by_case_r.get(c.id, [])
            if not group:
                continue
            lines.append(f"- **{c.id}** ({c.title}):")
            for o in group:
                sc = scores[(o.model_spec_id, "routing", c.id)]
                misses = [
                    f"{ck.field}={ck.actual} (exp {ck.expected})"
                    for ck in sc.checks
                    if not ck.passed
                ]
                status = "ALL PASS" if not misses else "; ".join(misses)
                lines.append(
                    f"  - `{o.model_spec_id}` ({o.elapsed_ms:.0f}ms, ${o.cost_usd:.5f}): {status}"
                )

    # ------------------------------------------------------------------
    # Task 2: Visual Grounding
    # ------------------------------------------------------------------
    if "grounding" in tasks:
        lines += [
            "",
            "## 3. Task 2: Visual Fact-Checking & Spatial Grounding (`grounding`, 12 facts, `high` res)",
            "",
            "| model | score | V3 bird_ownership trap | V3 board_has_tree | V3 gold_hidden | avg think | avg latency | avg $/call |",
            "|---|---:|:---:|:---:|:---:|---:|---:|---:|",
        ]
        by_model_g = {
            (o.model_spec_id, o.case_id): o
            for o in outcomes
            if o.task == "grounding"
        }
        for mid in model_ids:
            stat = _summarize_model_task(mid, "grounding", outcomes, scores)
            if stat is None:
                continue
            v3 = by_model_g.get((mid, "V3_bird_ui_trap"))
            p3 = v3.parsed if v3 and v3.parsed else {}
            bird_ok = "PASS" if p3.get("bird_ownership") == "in_shop_unbought" else f"FAIL ({p3.get('bird_ownership')})"
            tree_ok = "PASS" if p3.get("board_has_property_tree") is True else f"FAIL ({p3.get('board_has_property_tree')})"
            gold_ok = "PASS" if p3.get("gold_is_visible") is False else f"FAIL ({p3.get('gold_is_visible')})"
            lines.append(
                f"| {MODEL_SPECS[mid].label} "
                f"| {_fmt_pct(stat['passed'], stat['total'])} "
                f"| {bird_ok} | {tree_ok} | {gold_ok} "
                f"| {stat['avg_think']:.0f} "
                f"| {stat['avg_ms']:.0f} ms "
                f"| ${stat['avg_cost']:.5f} |"
            )

        lines += ["", "### Grounding per-case misses", ""]
        for c in GROUNDING_CASES:
            lines.append(f"- **{c.id}** ({c.title}):")
            for mid in model_ids:
                if (mid, "grounding", c.id) not in scores:
                    continue
                sc = scores[(mid, "grounding", c.id)]
                o = by_model_g[(mid, c.id)]
                misses = [
                    f"{ck.field}={ck.actual} (exp {ck.expected})"
                    for ck in sc.checks
                    if not ck.passed
                ]
                status = "ALL PASS" if not misses else "; ".join(misses)
                lines.append(f"  - `{mid}` ({o.elapsed_ms:.0f}ms): {status}")

    # ------------------------------------------------------------------
    # Task 3: Temporal Diff
    # ------------------------------------------------------------------
    if "temporal_diff" in tasks:
        lines += [
            "",
            "## 4. Task 3: Multi-Frame Temporal Causality (`temporal_diff`, 3 pairs / 10 checks, `medium` res)",
            "",
            "| model | score | T1 idle | T2 bought+x2 | T3 dragging | avg think | avg latency | avg $/call |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for mid in model_ids:
            stat = _summarize_model_task(mid, "temporal_diff", outcomes, scores)
            if stat is None:
                continue
            t1 = scores.get((mid, "temporal_diff", "T1_idle_18s"))
            t2 = scores.get((mid, "temporal_diff", "T2_bought_tree_synergy"))
            t3 = scores.get((mid, "temporal_diff", "T3_started_drag"))
            lines.append(
                f"| {MODEL_SPECS[mid].label} "
                f"| {_fmt_pct(stat['passed'], stat['total'])} "
                f"| {f'{t1.passed}/{t1.total}' if t1 else '–'} "
                f"| {f'{t2.passed}/{t2.total}' if t2 else '–'} "
                f"| {f'{t3.passed}/{t3.total}' if t3 else '–'} "
                f"| {stat['avg_think']:.0f} "
                f"| {stat['avg_ms']:.0f} ms "
                f"| ${stat['avg_cost']:.5f} |"
            )

        lines += ["", "### Temporal diff per-pair misses", ""]
        by_model_t = {
            (o.model_spec_id, o.case_id): o
            for o in outcomes
            if o.task == "temporal_diff"
        }
        for c in TEMPORAL_CASES:
            lines.append(f"- **{c.id}** ({c.title}):")
            for mid in model_ids:
                if (mid, "temporal_diff", c.id) not in scores:
                    continue
                sc = scores[(mid, "temporal_diff", c.id)]
                o = by_model_t[(mid, c.id)]
                misses = [
                    f"{ck.field}={ck.actual} (exp {ck.expected})"
                    for ck in sc.checks
                    if not ck.passed
                ]
                status = "ALL PASS" if not misses else "; ".join(misses)
                lines.append(f"  - `{mid}` ({o.elapsed_ms:.0f}ms): {status}")

    # ------------------------------------------------------------------
    # Task 4: Open-Ended State Extraction (LLMs Only)
    # ------------------------------------------------------------------
    if "state_extract" in tasks:
        lines += [
            "",
            "## 5. Task 4: Open-Ended State Extraction (`state_extract`, 4 frames / 44 fields, `high` res, LLMs only)",
            "",
            "| model | field accuracy | occluded hallucinations | avg think | avg latency | avg $/call |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for mid in model_ids:
            stat = _summarize_model_task(mid, "state_extract", outcomes, scores)
            if stat is None:
                continue
            hall, tot_occ = compute_occlusion_hallucination_rate(mid, outcomes)
            lines.append(
                f"| {MODEL_SPECS[mid].label} "
                f"| {_fmt_pct(stat['passed'], stat['total'])} "
                f"| {hall}/{tot_occ} "
                f"| {stat['avg_think']:.0f} "
                f"| {stat['avg_ms']:.0f} ms "
                f"| ${stat['avg_cost']:.4f} |"
            )

        lines += ["", "### State extraction per-frame misses", ""]
        by_model_e = {
            (o.model_spec_id, o.case_id): o
            for o in outcomes
            if o.task == "state_extract"
        }
        for c in EXTRACT_CASES:
            lines.append(f"- **{c.id}** ({c.title}):")
            for mid in model_ids:
                if (mid, "state_extract", c.id) not in scores:
                    continue
                sc = scores[(mid, "state_extract", c.id)]
                o = by_model_e[(mid, c.id)]
                misses = [
                    f"{ck.field}={ck.actual} (exp {ck.expected})"
                    for ck in sc.checks
                    if not ck.passed
                ]
                status = "ALL PASS" if not misses else "; ".join(misses)
                lines.append(f"  - `{mid}` ({o.elapsed_ms:.0f}ms, ${o.cost_usd:.4f}): {status}")

    # ------------------------------------------------------------------
    # Task 5: End-to-End Companion & Strategy Generation
    # ------------------------------------------------------------------
    if "assistant_gen" in tasks:
        lines += [
            "",
            "## 6. Task 5: End-to-End Companion & Strategy Generation (`assistant_gen`, `high` res, LLMs only)",
            "",
            "| model | sanity checks | avg think | avg TTFT | avg total | avg $/call |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for mid in model_ids:
            stat = _summarize_model_task(mid, "assistant_gen", outcomes, scores)
            if stat is None:
                continue
            ttft_s = f"{stat['avg_ttft_ms'] / 1000:.2f}s" if stat["avg_ttft_ms"] is not None else "–"
            lines.append(
                f"| {MODEL_SPECS[mid].label} "
                f"| {_fmt_pct(stat['passed'], stat['total'])} "
                f"| {stat['avg_think']:.0f} "
                f"| {ttft_s} "
                f"| {stat['avg_ms'] / 1000:.2f}s "
                f"| ${stat['avg_cost']:.4f} |"
            )

        lines += ["", "### Side-by-side replies", ""]
        by_model_gen = {
            (o.model_spec_id, o.case_id): o
            for o in outcomes
            if o.task == "assistant_gen"
        }
        for c in GEN_CASES:
            lines += [f"#### {c.id}: {c.title}", "", f"- Eval focus: {c.eval_notes}", ""]
            for mid in model_ids:
                o = by_model_gen.get((mid, c.id))
                if o is None:
                    continue
                sc = scores[(mid, "assistant_gen", c.id)]
                ttft_str = f"{o.ttft_ms / 1000:.2f}s" if o.ttft_ms is not None else "n/a"
                check_flags = ", ".join(
                    f"{ck.field}={'OK' if ck.passed else 'MISS'}" for ck in sc.checks
                )
                lines.append(
                    f"**{MODEL_SPECS[mid].label}** "
                    f"(TTFT {ttft_str}, total {o.elapsed_ms / 1000:.2f}s, think {o.reasoning_tokens}, "
                    f"${o.cost_usd:.4f} | {check_flags})"
                )
                lines.append("")
                body = o.text if not o.error else f"ERROR: {o.error}"
                lines += [f"> {line}" for line in (body.splitlines() or ["(empty)"])]
                lines.append("")

    # ------------------------------------------------------------------
    # Pipeline Simulation
    # ------------------------------------------------------------------
    estimates = simulate_pipelines(outcomes, scores)
    if estimates:
        lines += [
            "",
            "## 7. Simulated 1-Hour Watch-Loop Pipeline Comparison",
            "",
            f"Traffic assumptions (after local pixel-diff gate): "
            f"`{SIM_ROUTING_CALLS_HR}` routing calls/hr, `{SIM_EXTRACT_CALLS_HR}` state extractions/hr, "
            f"`{SIM_COMPANION_CALLS_HR}` companion replies/hr, `{SIM_ADVICE_CALLS_HR}` deep strategy calls/hr.",
            "",
            "| Architecture | $/hr total | router $/hr | extract $/hr | companion $/hr | advice $/hr | companion E2E TTFT | advice E2E TTFT | router acc | extract acc |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for est in estimates:
            lines.append(
                f"| {est.arch.name} "
                f"| **${est.hourly_cost_usd:.3f}** "
                f"| ${est.router_cost_usd:.3f} "
                f"| ${est.extractor_cost_usd:.3f} "
                f"| ${est.companion_cost_usd:.3f} "
                f"| ${est.advisor_cost_usd:.3f} "
                f"| {est.companion_e2e_s:.2f}s "
                f"| {est.advice_e2e_s:.2f}s "
                f"| {est.router_acc_pct:.1f}% "
                f"| {est.extract_acc_pct:.1f}% |"
            )

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    payload = {
        "timestamp": stamp,
        "models": model_ids,
        "tasks": tasks,
        "total_cost_usd": total_cost,
        "outcomes": [asdict(o) for o in outcomes],
        "scores": {
            f"{m}|{t}|{c}": asdict(s) for (m, t, c), s in scores.items()
        },
    }
    json_path.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            default=lambda obj: sorted(obj) if isinstance(obj, set) else str(obj),
        ),
        encoding="utf-8",
    )
    return md_path, json_path
