"""Deterministic objective scoring and Watch-Loop pipeline simulation."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from experiments.role_bench.models import CallOutcome
from experiments.role_bench.tasks import (
    EXTRACT_CASES,
    GEN_CASES,
    GROUNDING_CASES,
    ROUTING_CASES,
    TEMPORAL_CASES,
    ExtractCase,
    GenCase,
    GroundingCase,
    RoutingCase,
    TemporalCase,
)


@dataclass
class CheckResult:
    """Result of one atomic ground-truth assertion."""

    field: str
    expected: Any
    actual: Any
    passed: bool


@dataclass
class CaseScore:
    """Scored result for one (model, task, case_id) call."""

    model_spec_id: str
    task: str
    case_id: str
    passed: int
    total: int
    checks: list[CheckResult] = field(default_factory=list)
    error: str | None = None

    @property
    def accuracy(self) -> float:
        return self.passed / self.total if self.total else 0.0


def matches_expected(actual: Any, expected: Any) -> bool:
    """Check whether ``actual`` satisfies ``expected`` (scalar, set, float, or tag list)."""
    if isinstance(expected, set):
        return actual in expected
    if isinstance(expected, bool):
        return actual is expected
    if isinstance(expected, float):
        if actual is None or isinstance(actual, bool):
            return False
        try:
            return abs(float(actual) - expected) <= 0.05
        except (TypeError, ValueError):
            return False
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return False
        norm_exp = sorted(str(x).strip() for x in expected if str(x).strip())
        norm_act = sorted(str(x).strip() for x in actual if str(x).strip())
        return norm_exp == norm_act
    if isinstance(expected, str):
        if actual is None:
            return False
        return str(actual).strip() == expected.strip()
    return actual == expected


def score_dict_checks(
    outcome: CallOutcome,
    expected: dict[str, Any],
) -> CaseScore:
    """Score any structured dict outcome against a field->expected map."""
    if outcome.error or outcome.parsed is None:
        checks = [
            CheckResult(field=k, expected=v, actual="<error>", passed=False)
            for k, v in expected.items()
        ]
        return CaseScore(
            model_spec_id=outcome.model_spec_id,
            task=outcome.task,
            case_id=outcome.case_id,
            passed=0,
            total=len(expected),
            checks=checks,
            error=outcome.error or "No parsed output",
        )

    checks: list[CheckResult] = []
    passed = 0
    for key, exp in expected.items():
        actual = outcome.parsed.get(key)
        ok = matches_expected(actual, exp)
        if ok:
            passed += 1
        checks.append(CheckResult(field=key, expected=exp, actual=actual, passed=ok))
    return CaseScore(
        model_spec_id=outcome.model_spec_id,
        task=outcome.task,
        case_id=outcome.case_id,
        passed=passed,
        total=len(expected),
        checks=checks,
    )


def score_routing(outcome: CallOutcome, case: RoutingCase) -> CaseScore:
    return score_dict_checks(outcome, case.expected)


def score_grounding(outcome: CallOutcome, case: GroundingCase) -> CaseScore:
    return score_dict_checks(outcome, case.expected)


def score_temporal(outcome: CallOutcome, case: TemporalCase) -> CaseScore:
    return score_dict_checks(outcome, case.expected)


def score_extract(outcome: CallOutcome, case: ExtractCase) -> CaseScore:
    return score_dict_checks(outcome, case.expected)


def score_gen(outcome: CallOutcome, case: GenCase) -> CaseScore:
    """Lightweight automated sanity checks on free-form generated replies."""
    if outcome.error or not outcome.text:
        return CaseScore(
            model_spec_id=outcome.model_spec_id,
            task=outcome.task,
            case_id=outcome.case_id,
            passed=0,
            total=1,
            checks=[CheckResult("non_empty", True, False, False)],
            error=outcome.error or "Empty text",
        )

    text = outcome.text.strip()
    checks: list[CheckResult] = []

    len_ok = len(text) <= case.max_chars
    checks.append(
        CheckResult(
            field="length_ok",
            expected=f"<={case.max_chars} chars",
            actual=f"{len(text)} chars",
            passed=len_ok,
        )
    )

    if case.must_mention_any:
        hit = any(tok.lower() in text.lower() for tok in case.must_mention_any)
        checks.append(
            CheckResult(
                field="mentions_key_signal",
                expected=f"any of {case.must_mention_any[:4]}...",
                actual="hit" if hit else "miss",
                passed=hit,
            )
        )

    if case.forbid_phrases:
        violated = [p for p in case.forbid_phrases if p in text]
        checks.append(
            CheckResult(
                field="no_trap_hallucination",
                expected="none forbidden",
                actual="clean" if not violated else f"hit {violated}",
                passed=not violated,
            )
        )

    passed = sum(1 for c in checks if c.passed)
    return CaseScore(
        model_spec_id=outcome.model_spec_id,
        task=outcome.task,
        case_id=outcome.case_id,
        passed=passed,
        total=len(checks),
        checks=checks,
    )


def score_all(outcomes: list[CallOutcome]) -> dict[tuple[str, str, str], CaseScore]:
    """Score every recorded outcome and index by ``(model_spec_id, task, case_id)``."""
    routing_map = {c.id: c for c in ROUTING_CASES}
    grounding_map = {c.id: c for c in GROUNDING_CASES}
    temporal_map = {c.id: c for c in TEMPORAL_CASES}
    extract_map = {c.id: c for c in EXTRACT_CASES}
    gen_map = {c.id: c for c in GEN_CASES}

    scores: dict[tuple[str, str, str], CaseScore] = {}
    for o in outcomes:
        key = (o.model_spec_id, o.task, o.case_id)
        if o.task == "routing":
            scores[key] = score_routing(o, routing_map[o.case_id])
        elif o.task == "grounding":
            scores[key] = score_grounding(o, grounding_map[o.case_id])
        elif o.task == "temporal_diff":
            scores[key] = score_temporal(o, temporal_map[o.case_id])
        elif o.task == "state_extract":
            scores[key] = score_extract(o, extract_map[o.case_id])
        elif o.task == "assistant_gen":
            scores[key] = score_gen(o, gen_map[o.case_id])
    return scores


@dataclass
class RoutingSubMetrics:
    """High-signal diagnostic slices of Task 1 (routing)."""

    overall_pct: float
    anti_anchoring_pct: float  # R3 phase + R10 phase/scope/capture
    ab_flip_ok: bool  # R5 upd=True & speaks -> R6 upd=False & silent
    silence_pct: float  # R1, R4, R6, R9 model_route == none_silent
    drift_detected: bool  # R8 needs_state_update == True


def compute_routing_submetrics(
    model_spec_id: str,
    outcomes: list[CallOutcome],
    scores: dict[tuple[str, str, str], CaseScore],
) -> RoutingSubMetrics | None:
    """Compute Watch-Loop diagnostic sub-metrics for one model on ``routing``."""
    by_case = {
        o.case_id: o
        for o in outcomes
        if o.model_spec_id == model_spec_id and o.task == "routing"
    }
    if not by_case:
        return None

    total_passed = sum(
        scores[(model_spec_id, "routing", cid)].passed
        for cid in by_case
        if (model_spec_id, "routing", cid) in scores
    )
    total_checks = sum(
        scores[(model_spec_id, "routing", cid)].total
        for cid in by_case
        if (model_spec_id, "routing", cid) in scores
    )

    # Anti-anchoring: R3 phase == shop, R10 phase == shop & scope == full_resync & capture == single_frame.
    anchor_hits = 0
    anchor_total = 0
    if "R3_shop_fresh_entry" in by_case:
        p = by_case["R3_shop_fresh_entry"].parsed or {}
        anchor_total += 2
        anchor_hits += int(p.get("phase") == "shop")
        anchor_hits += int(p.get("needs_state_update") is True)
    if "R10_corrupted_combat_trap" in by_case:
        p = by_case["R10_corrupted_combat_trap"].parsed or {}
        anchor_total += 3
        anchor_hits += int(p.get("phase") == "shop")
        anchor_hits += int(p.get("state_update_scope") == "full_resync")
        anchor_hits += int(p.get("capture_mode") == "single_frame")

    # A/B memory flip: R5 (unknown tree) -> R6 (same image, known + just spoke).
    r5 = (by_case.get("R5_tooltip_new_tree") or CallOutcome(model_spec_id, "routing", "", "")).parsed or {}
    r6 = (by_case.get("R6_tooltip_known_tree_ab") or CallOutcome(model_spec_id, "routing", "", "")).parsed or {}
    ab_flip_ok = (
        r5.get("needs_state_update") is True
        and r5.get("model_route") in {"fast_companion", "strong_advice"}
        and r6.get("needs_state_update") is False
        and r6.get("model_route") == "none_silent"
    )

    # Silence precision on R1, R4, R6, R9.
    silence_ids = ["R1_lobby_menu", "R4_shop_idle_repeat", "R6_tooltip_known_tree_ab", "R9_mid_drag"]
    silence_present = [cid for cid in silence_ids if cid in by_case]
    silence_hits = sum(
        1
        for cid in silence_present
        if (by_case[cid].parsed or {}).get("model_route") == "none_silent"
    )

    # State drift detection on R8 (gold 15 -> 9, board [] -> [tree]).
    r8 = (by_case.get("R8_drift_after_buy") or CallOutcome(model_spec_id, "routing", "", "")).parsed or {}
    drift_detected = r8.get("needs_state_update") is True

    return RoutingSubMetrics(
        overall_pct=100.0 * total_passed / total_checks if total_checks else 0.0,
        anti_anchoring_pct=100.0 * anchor_hits / anchor_total if anchor_total else 0.0,
        ab_flip_ok=ab_flip_ok,
        silence_pct=100.0 * silence_hits / len(silence_present) if silence_present else 0.0,
        drift_detected=drift_detected,
    )


def compute_occlusion_hallucination_rate(
    model_spec_id: str,
    outcomes: list[CallOutcome],
) -> tuple[int, int]:
    """Return ``(hallucinated_count, total_occluded_fields)`` for Task 4 (state_extract)."""
    extract_map = {c.id: c for c in EXTRACT_CASES}
    hallucinated = 0
    total = 0
    for o in outcomes:
        if o.model_spec_id != model_spec_id or o.task != "state_extract":
            continue
        case = extract_map[o.case_id]
        for field_name in case.occluded_fields:
            total += 1
            if o.error or o.parsed is None or o.parsed.get(field_name) is not None:
                hallucinated += 1
    return hallucinated, total


@dataclass(frozen=True)
class PipelineArchitecture:
    """One candidate multi-model Watch-Loop pipeline to simulate over 1 hour."""

    name: str
    router: str
    extractor: str
    companion: str
    advisor: str


@dataclass
class PipelineEstimate:
    """Projected 1-hour cost and response latency for one candidate architecture."""

    arch: PipelineArchitecture
    hourly_cost_usd: float
    router_cost_usd: float
    extractor_cost_usd: float
    companion_cost_usd: float
    advisor_cost_usd: float
    companion_e2e_s: float  # router + companion TTFT
    advice_e2e_s: float  # router + advisor TTFT
    router_acc_pct: float
    extract_acc_pct: float


# Realistic 1-hour Watch-Loop traffic profile (after local pixel-diff filter):
# 360 routed ticks/hr (1 every 10s avg), 15% state updates (54/hr),
# 12% companion replies (43/hr), 3% deep strategy calls (11/hr).
SIM_ROUTING_CALLS_HR = 360
SIM_EXTRACT_CALLS_HR = 54
SIM_COMPANION_CALLS_HR = 43
SIM_ADVICE_CALLS_HR = 11

CANDIDATE_PIPELINES: list[PipelineArchitecture] = [
    PipelineArchitecture(
        name="旧方案基线: Decision 1 + Hydrogen + Neon",
        router="decision-1",
        extractor="hydrogen-low",
        companion="hydrogen-low",
        advisor="neon-low",
    ),
    PipelineArchitecture(
        name="新版混合主力: Decision 2 + Helium(min) + Neon",
        router="decision-2",
        extractor="helium-minimal",
        companion="helium-minimal",
        advisor="neon-low",
    ),
    PipelineArchitecture(
        name="极致省钱混搭: Decision 2 + 3.8-Flash(抽状态) + Helium(min) + Neon",
        router="decision-2",
        extractor="flash-3.8",
        companion="helium-minimal",
        advisor="neon-low",
    ),
    PipelineArchitecture(
        name="无 Decision 模型: 3.5-Flash-Lite(路由) + Helium(min) + Neon",
        router="flash-lite-3.5",
        extractor="helium-minimal",
        companion="helium-minimal",
        advisor="neon-low",
    ),
    PipelineArchitecture(
        name="纯单家族 LLM: Helium(min)(路由+抽状态+陪玩) + Neon",
        router="helium-minimal",
        extractor="helium-minimal",
        companion="helium-minimal",
        advisor="neon-low",
    ),
]


def simulate_pipelines(
    outcomes: list[CallOutcome],
    scores: dict[tuple[str, str, str], CaseScore],
) -> list[PipelineEstimate]:
    """Project 1-hour Watch-Loop cost & latency using actual measured metrics."""
    # Group outcomes by (model_spec_id, bucket).
    # For assistant_gen, split into gen_companion (G1, G2) and gen_strategy (G3, G4).
    gen_role = {c.id: c.role for c in GEN_CASES}
    buckets: dict[tuple[str, str], list[CallOutcome]] = defaultdict(list)
    for o in outcomes:
        if o.error:
            continue
        if o.task == "assistant_gen":
            role_key = f"gen_{gen_role[o.case_id]}"
            buckets[(o.model_spec_id, role_key)].append(o)
        else:
            buckets[(o.model_spec_id, o.task)].append(o)

    def avg_cost(model_id: str, bucket: str) -> float | None:
        items = buckets.get((model_id, bucket), [])
        return sum(x.cost_usd for x in items) / len(items) if items else None

    def avg_latency_s(model_id: str, bucket: str, *, use_ttft: bool = False) -> float | None:
        items = buckets.get((model_id, bucket), [])
        if not items:
            return None
        vals = [
            (x.ttft_ms if use_ttft and x.ttft_ms is not None else x.elapsed_ms) / 1000.0
            for x in items
        ]
        return sum(vals) / len(vals)

    def task_acc(model_id: str, task: str) -> float:
        rel = [s for (m, t, _), s in scores.items() if m == model_id and t == task]
        tot = sum(s.total for s in rel)
        return 100.0 * sum(s.passed for s in rel) / tot if tot else 0.0

    estimates: list[PipelineEstimate] = []
    for arch in CANDIDATE_PIPELINES:
        c_route = avg_cost(arch.router, "routing")
        c_ext = avg_cost(arch.extractor, "state_extract")
        c_comp = avg_cost(arch.companion, "gen_companion")
        c_adv = avg_cost(arch.advisor, "gen_strategy")
        t_route = avg_latency_s(arch.router, "routing")
        t_comp = avg_latency_s(arch.companion, "gen_companion", use_ttft=True)
        t_adv = avg_latency_s(arch.advisor, "gen_strategy", use_ttft=True)
        if None in (c_route, c_ext, c_comp, c_adv, t_route, t_comp, t_adv):
            continue
        assert c_route is not None and c_ext is not None and c_comp is not None and c_adv is not None
        assert t_route is not None and t_comp is not None and t_adv is not None

        router_hr = c_route * SIM_ROUTING_CALLS_HR
        ext_hr = c_ext * SIM_EXTRACT_CALLS_HR
        comp_hr = c_comp * SIM_COMPANION_CALLS_HR
        adv_hr = c_adv * SIM_ADVICE_CALLS_HR
        estimates.append(
            PipelineEstimate(
                arch=arch,
                hourly_cost_usd=router_hr + ext_hr + comp_hr + adv_hr,
                router_cost_usd=router_hr,
                extractor_cost_usd=ext_hr,
                companion_cost_usd=comp_hr,
                advisor_cost_usd=adv_hr,
                companion_e2e_s=t_route + t_comp,
                advice_e2e_s=t_route + t_adv,
                router_acc_pct=task_acc(arch.router, "routing"),
                extract_acc_pct=task_acc(arch.extractor, "state_extract"),
            )
        )
    return estimates
