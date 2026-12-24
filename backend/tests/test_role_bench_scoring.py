"""Offline unit tests for the multi-role benchmark schemas, scoring, and simulator."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from google.genai import _transformers

from app.capture import CAPTURES_DIR
from experiments.role_bench.__main__ import build_plan
from experiments.role_bench.models import (
    DEFAULT_MODEL_IDS,
    MODEL_SPECS,
    CallOutcome,
    estimate_cost,
    normalize_decision_answers,
    to_decision_questions,
    to_llm_pydantic_model,
)
from experiments.role_bench.scoring import (
    compute_occlusion_hallucination_rate,
    compute_routing_submetrics,
    score_all,
    simulate_pipelines,
)
from experiments.role_bench.tasks import (
    ALL_TASKS,
    EXTRACT_CASES,
    GEN_CASES,
    GROUNDING_CASES,
    ROUTING_CASES,
    ROUTING_QUESTIONS,
    TEMPORAL_CASES,
    StateExtractOutput,
)


class TestRoleBench(unittest.TestCase):
    """Verify schemas, screenshots, scoring, and pipeline simulator offline."""

    def test_all_referenced_screenshots_exist(self) -> None:
        names: set[str] = set()
        names.update(c.image_name for c in ROUTING_CASES)
        names.update(c.image_name for c in GROUNDING_CASES)
        for c in TEMPORAL_CASES:
            names.add(c.before_image)
            names.add(c.after_image)
        names.update(c.image_name for c in EXTRACT_CASES)
        names.update(c.image_name for c in GEN_CASES)

        sorted_names = sorted(names)
        if not any((CAPTURES_DIR / name).is_file() for name in sorted_names):
            self.skipTest(
                "Local git-ignored benchmark screenshots are absent in clean checkouts."
            )

        for name in sorted_names:
            self.assertTrue(
                (CAPTURES_DIR / name).is_file(), f"Missing screenshot: {name}"
            )

    def test_all_schemas_convert_cleanly_for_google_genai(self) -> None:
        routing_cls = to_llm_pydantic_model("RoutingSchema", ROUTING_QUESTIONS)
        self.assertIsNotNone(_transformers.t_schema(None, routing_cls))

        for case in GROUNDING_CASES:
            cls = to_llm_pydantic_model(f"G_{case.id}", case.questions)
            self.assertIsNotNone(_transformers.t_schema(None, cls))
            self.assertEqual(len(to_decision_questions(case.questions)), len(case.questions))

        for case in TEMPORAL_CASES:
            cls = to_llm_pydantic_model(f"T_{case.id}", case.questions)
            self.assertIsNotNone(_transformers.t_schema(None, cls))

        self.assertIsNotNone(_transformers.t_schema(None, StateExtractOutput))

    def test_build_plan_skips_llm_only_tasks_for_decision_models(self) -> None:
        plan = build_plan(DEFAULT_MODEL_IDS, ALL_TASKS)
        dec_tasks = {
            c.task for c in plan if MODEL_SPECS[c.model_spec_id].kind == "decision"
        }
        llm_tasks = {
            c.task for c in plan if MODEL_SPECS[c.model_spec_id].kind == "llm"
        }
        self.assertEqual(dec_tasks, {"routing", "grounding", "temporal_diff"})
        self.assertEqual(llm_tasks, set(ALL_TASKS))

    def test_normalize_decision_answers(self) -> None:
        raw = {
            "phase": SimpleNamespace(
                type="choice",
                choice="shop",
                confidence=0.95,
                probabilities={"shop": 0.95},
            ),
            "has_tooltip_open": SimpleNamespace(
                type="noul", noul=0.88, confidence=0.88
            ),
            "is_mid_action": SimpleNamespace(
                type="noul", noul=0.12, confidence=0.88
            ),
        }
        canonical, details = normalize_decision_answers(raw, ROUTING_QUESTIONS[:3])
        self.assertEqual(
            canonical,
            {"phase": "shop", "has_tooltip_open": True, "is_mid_action": False},
        )
        self.assertAlmostEqual(details["has_tooltip_open"]["noul"], 0.88)

    def test_scoring_and_submetrics_perfect_vs_hallucinated(self) -> None:
        outcomes: list[CallOutcome] = []
        for c in ROUTING_CASES:
            parsed = {
                k: (next(iter(v)) if isinstance(v, set) else v)
                for k, v in c.expected.items()
            }
            outcomes.append(
                CallOutcome(
                    model_spec_id="decision-2",
                    task="routing",
                    case_id=c.id,
                    resolution="medium",
                    elapsed_ms=250.0,
                    cost_usd=0.0002,
                    parsed=parsed,
                )
            )

        for c in EXTRACT_CASES:
            parsed = dict(c.expected)
            if c.id == "E2_tree_tooltip":
                parsed["gold"] = 9
            outcomes.append(
                CallOutcome(
                    model_spec_id="helium-minimal",
                    task="state_extract",
                    case_id=c.id,
                    resolution="high",
                    elapsed_ms=2000.0,
                    cost_usd=0.005,
                    parsed=parsed,
                )
            )

        scores = score_all(outcomes)
        sub = compute_routing_submetrics("decision-2", outcomes, scores)
        self.assertIsNotNone(sub)
        assert sub is not None
        self.assertEqual(sub.overall_pct, 100.0)
        self.assertEqual(sub.anti_anchoring_pct, 100.0)
        self.assertTrue(sub.ab_flip_ok)
        self.assertEqual(sub.silence_pct, 100.0)
        self.assertTrue(sub.drift_detected)

        hall, total_occ = compute_occlusion_hallucination_rate(
            "helium-minimal", outcomes
        )
        self.assertEqual((hall, total_occ), (1, 5))

    def test_estimate_cost_and_pipeline_simulator(self) -> None:
        cost_d2 = estimate_cost(
            MODEL_SPECS["decision-2"],
            input_tokens=2000,
            cached_tokens=0,
            output_tokens=0,
        )
        self.assertAlmostEqual(cost_d2, 0.0002)

        outcomes = [
            CallOutcome(
                "decision-2",
                "routing",
                "R1_lobby_menu",
                "medium",
                elapsed_ms=200,
                ttft_ms=200,
                cost_usd=0.0002,
                parsed=ROUTING_CASES[0].expected,
            ),
            CallOutcome(
                "helium-minimal",
                "state_extract",
                "E1_shop_clean",
                "high",
                elapsed_ms=2000,
                ttft_ms=2000,
                cost_usd=0.005,
                parsed=EXTRACT_CASES[0].expected,
            ),
            CallOutcome(
                "helium-minimal",
                "assistant_gen",
                "G1_companion_event",
                "high",
                elapsed_ms=1500,
                ttft_ms=1300,
                cost_usd=0.002,
                text="看看这三个遭遇，左边是商人！",
            ),
            CallOutcome(
                "neon-low",
                "assistant_gen",
                "G3_strategy_bird_with_state",
                "high",
                elapsed_ms=12000,
                ttft_ms=10000,
                cost_usd=0.02,
                text="直接花 2 金币买下这只鸟！",
            ),
        ]
        scores = score_all(outcomes)
        estimates = simulate_pipelines(outcomes, scores)
        self.assertEqual(len(estimates), 1)
        est = estimates[0]
        self.assertEqual(est.arch.router, "decision-2")
        self.assertAlmostEqual(est.companion_e2e_s, 1.5)
        expected_hr = 360 * 0.0002 + 54 * 0.005 + 43 * 0.002 + 11 * 0.02
        self.assertAlmostEqual(est.hourly_cost_usd, expected_hr)

    def test_json_serialization_handles_set_expected_values(self) -> None:
        import json
        from dataclasses import asdict

        outcome = CallOutcome(
            "decision-2",
            "routing",
            "R2_event_fresh",
            "medium",
            parsed={"phase": "event_choice"},
        )
        scores = score_all([outcome])
        serialized = json.dumps(
            {f"{m}|{t}|{c}": asdict(s) for (m, t, c), s in scores.items()},
            ensure_ascii=False,
            default=lambda obj: sorted(obj) if isinstance(obj, set) else str(obj),
        )
        self.assertIn("hud_and_board", serialized)


if __name__ == "__main__":
    unittest.main()
