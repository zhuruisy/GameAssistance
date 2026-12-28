"""Offline unit tests for ``app.overlay.schemas`` and SSE overlay_scene integration."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import unittest
from pathlib import Path

from pydantic import ValidationError

from app.api.controller import SessionController
from app.config import Settings
from app.events import (
    build_outbound_overlay_scene_event,
    format_sse_event,
)
from app.overlay import (
    AffixDiffCardPayload,
    AffixDiffRow,
    ComboSequenceCardPayload,
    ComboSequenceStep,
    CountdownTimerEntry,
    CountdownTimersCardPayload,
    CraftingRecipeCardPayload,
    ItemRecommendationCardPayload,
    OverlayScenePayload,
    RecipeComponentEntry,
    RecommendedItemEntry,
    SpatialAnnotation,
    SpatialPathAnnotation,
    SpatialTextOverlay,
    SpatialZoneOverlay,
    TacticalQuickBullet,
    TacticalQuickCardPayload,
    ThreatTargetCardPayload,
    ThreatTargetEntry,
    TranslatedTextLine,
    WinConditionCardPayload,
    compute_expanded_roi_box_2d,
    extract_grounded_boxes_with_engine,
    is_small_spatial_box,
    normalize_box_2d,
    normalize_point_2d,
    remap_crop_box_to_fullscreen,
    validate_inline_image_data_url,
)
from app.session.types import (
    ModelRoute,
    ReplyCompletedEvent,
    ReplyOrigin,
    ReplyStartedEvent,
    UserQuestionEvent,
)
from app.engines.base import ReplyResult


class TestOverlaySchemas(unittest.TestCase):
    def test_importing_overlay_never_imports_fastapi(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; import app.overlay; "
                    "assert 'fastapi' not in sys.modules; "
                    "assert 'starlette' not in sys.modules; "
                    "assert 'cv2' not in sys.modules"
                ),
            ],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_normalize_box_2d_clamps_swaps_and_rejects_bad_inputs(self) -> None:
        self.assertEqual(normalize_box_2d([-10, 50, 1050, 200]), (0, 50, 1000, 200))
        self.assertEqual(normalize_box_2d([400, 600, 200, 300]), (200, 300, 400, 600))
        with self.assertRaises(ValueError):
            normalize_box_2d([100, 100, 101, 200])  # span < 4
        with self.assertRaises(ValueError):
            normalize_box_2d([0, 0, 100])  # wrong length
        with self.assertRaises(ValueError):
            normalize_box_2d([True, 0, 100, 100])  # bool rejected
        with self.assertRaises(ValueError):
            normalize_box_2d([float("nan"), 0, 100, 100])

    def test_validate_inline_image_data_url_strips_external_urls(self) -> None:
        valid_jpeg = "data:image/jpeg;base64,/9j/4AAQSkZJRg=="
        self.assertEqual(validate_inline_image_data_url(valid_jpeg), valid_jpeg)
        self.assertIsNone(validate_inline_image_data_url("https://example.com/icon.png"))
        self.assertIsNone(validate_inline_image_data_url("http://evil.example/x.jpg"))
        self.assertIsNone(validate_inline_image_data_url("data:image/svg+xml;base64,AAAA"))
        self.assertIsNone(validate_inline_image_data_url("data:image/png;base64," + "A" * 800_000))

    def test_discriminated_cards_and_scene_validation(self) -> None:
        item_card = ItemRecommendationCardPayload(
            title="核心出装",
            items=(
                RecommendedItemEntry(
                    name="Black King Bar",
                    icon_src="https://untrusted.example/bkb.png",
                    category="defense",
                    status="buy_now",
                    reason_tag="反控",
                    crop_box_2d=(100, 200, 180, 280),
                ),
            ),
            why_tags=("对面控多",),
            source_label="屏幕实拍",
        )
        # External URL stripped automatically.
        self.assertIsNone(item_card.items[0].icon_src)

        affix_card = AffixDiffCardPayload(
            item_name="Ancestral Sword",
            verdict_badge="可重铸",
            rows=(
                AffixDiffRow(action="keep", current_text="暴击率 +8%"),
                AffixDiffRow(action="reroll", current_text="闪电抗性", target_text="易伤伤害"),
            ),
        )
        tactical_card = TacticalQuickCardPayload(
            headline="先控盾再逼高",
            bullets=(TacticalQuickBullet(text="等 BKB 冷却转好", tone="recommend"),),
        )

        for card in (item_card, affix_card, tactical_card):
            scene = OverlayScenePayload(
                reply_id=3,
                question_id=1,
                card=card,
                annotations=(
                    SpatialAnnotation(
                        annotation_id="a1",
                        box_2d=(500, 600, 580, 680),
                        label="这里买",
                        style="pointer_arrow",
                        tone="recommend",
                        step_number=1,
                    ),
                ),
            )
            wire = scene.to_wire_dict()
            self.assertEqual(wire["card"]["card_type"], card.card_type)
            self.assertEqual(wire["annotations"][0]["box_2d"], [500, 600, 580, 680])
            frame = format_sse_event(
                build_outbound_overlay_scene_event(event_id=9, scene=scene)
            )
            self.assertIn("event: overlay_scene\n", frame)

        with self.assertRaises(ValidationError):
            OverlayScenePayload(reply_id=1)  # neither card nor any spatial layer

    def test_two_stage_zoom_grounding_helpers_and_remapping(self) -> None:
        self.assertTrue(is_small_spatial_box((400, 200, 440, 230)))
        self.assertFalse(is_small_spatial_box((100, 100, 600, 600)))

        roi_box = compute_expanded_roi_box_2d((400, 200, 440, 230), margin_units=150)
        self.assertEqual(roi_box, (250, 50, 590, 380))

        # Near-edge box stays clamped and preserves minimum span.
        edge_roi = compute_expanded_roi_box_2d((5, 5, 35, 30), margin_units=100, min_span_units=280)
        self.assertEqual(edge_roi[0], 0)
        self.assertEqual(edge_roi[1], 0)
        self.assertGreaterEqual(edge_roi[2] - edge_roi[0], 280)
        self.assertGreaterEqual(edge_roi[3] - edge_roi[1], 280)

        # Center crop-local [500, 500, 600, 600] maps back accurately inside roi_box.
        remapped = remap_crop_box_to_fullscreen((250, 50, 590, 380), (500, 500, 600, 600))
        self.assertEqual(remapped, (420, 215, 454, 248))

        import numpy as np

        class _TwoStageFakeEngine:
            def __init__(self) -> None:
                self.requests = []

            async def generate_json(self, request, *, response_json_schema=None):
                del response_json_schema
                self.requests.append(request)
                if len(self.requests) == 1:
                    return ReplyResult(
                        text='{"annotations": [{"target": "幻影长矛手", "label": "幻影长矛手", "box_2d": [400, 200, 440, 230], "style": "pulse_ring", "tone": "recommend"}]}',
                        model="fake-strong",
                        ttft_s=0.1,
                        total_s=0.2,
                        input_tokens=10,
                        output_tokens=10,
                        reasoning_tokens=0,
                    )
                return ReplyResult(
                    text='{"found": true, "box_2d": [520, 540, 610, 630], "label": "幻影长矛手"}',
                    model="fake-strong",
                    ttft_s=0.1,
                    total_s=0.2,
                    input_tokens=10,
                    output_tokens=10,
                    reasoning_tokens=0,
                )

            async def stream(self, request):
                raise AssertionError("generate_json should be preferred when available")

            async def aclose(self):
                return None

        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        fake_engine = _TwoStageFakeEngine()
        results = asyncio.run(
            extract_grounded_boxes_with_engine(
                frame,
                ["幻影长矛手"],
                model_engine=fake_engine,
                language="zh-CN",
                grounding_tier="strong",
                enable_zoom_refinement=True,
                excluded_boxes=[("娜迦海妖", (400, 160, 440, 190))],
            )
        )
        self.assertEqual(len(fake_engine.requests), 2)
        self.assertEqual(fake_engine.requests[0].tier, "strong")
        self.assertEqual(fake_engine.requests[1].tier, "strong")
        self.assertIn("娜迦海妖", fake_engine.requests[0].text)
        self.assertIn("娜迦海妖", fake_engine.requests[1].text)
        self.assertEqual(len(results), 1)
        expected_box = remap_crop_box_to_fullscreen(roi_box, (520, 540, 610, 630))
        self.assertEqual(results[0].box_2d, expected_box)

    def test_step21e_spatial_layers_and_five_new_cards(self) -> None:
        self.assertEqual(normalize_point_2d([-5, 1080]), (0, 1000))
        with self.assertRaises(ValueError):
            normalize_point_2d([100])
        with self.assertRaises(ValueError):
            normalize_point_2d([True, 50])

        route_path = SpatialPathAnnotation(
            path_id="farm-1",
            points=((850, 120), (810, 180), (770, 140)),
            interpolation="curve",
            line_style="animated_flow",
            tone="recommend",
            label="三角区发育路线",
            show_waypoints=True,
        )
        cover_translation = SpatialTextOverlay(
            overlay_id="chat-cover",
            box_2d=(620, 40, 740, 320),
            placement="cover",
            title="聊天译文",
            lines=(
                TranslatedTextLine(speaker="Enemy", text="去打肉山了", tone="enemy"),
            ),
        )
        beside_translation = SpatialTextOverlay(
            overlay_id="chat-beside",
            box_2d=(580, 60, 720, 340),
            placement="beside",
            lines=(TranslatedTextLine(speaker="Ally", text="先集合开雾", tone="ally"),),
        )
        danger_zone = SpatialZoneOverlay(
            zone_id="fog-1",
            box_2d=(420, 460, 560, 620),
            shape="ellipse",
            tone="warning",
            label="无视野慎入",
        )

        # Path-only scene is valid even with card=None.
        path_only_scene = OverlayScenePayload(
            reply_id=15,
            paths=(route_path,),
            text_overlays=(cover_translation, beside_translation),
            zones=(danger_zone,),
        )
        wire_spatial = path_only_scene.to_wire_dict()
        self.assertEqual(len(wire_spatial["paths"]), 1)
        self.assertEqual(wire_spatial["text_overlays"][0]["placement"], "cover")
        self.assertEqual(wire_spatial["zones"][0]["shape"], "ellipse")

        new_cards = (
            WinConditionCardPayload(
                verdict="farm_avoid",
                headline="避战刷 BKB",
                advantage_score=-28,
                ally_edge_tags=("后期更强",),
                enemy_risk_tags=("潮汐有大",),
            ),
            ComboSequenceCardPayload(
                title="先手秒人连招",
                steps=(
                    ComboSequenceStep(key_label="Blink", action_label="跳刀", timing_note="瞬接"),
                    ComboSequenceStep(key_label="Q", action_label="控制"),
                ),
                summary_badge="爆发 1100",
                tip="确认对面没有救人酱油",
            ),
            ThreatTargetCardPayload(
                title="团战目标优先级",
                targets=(
                    ThreatTargetEntry(
                        target_name="Oracle",
                        priority="kill_first",
                        action_hint="先手秒掉断大",
                        danger_tags=("虚妄之诺",),
                    ),
                ),
            ),
            CraftingRecipeCardPayload(
                target_item_name="Black King Bar",
                total_cost_label="4050g",
                deficit_label="差 820g",
                progress_percent=78,
                components=(
                    RecipeComponentEntry(name="Ogre Axe", cost_label="1000g", owned=True),
                    RecipeComponentEntry(name="Mithril Hammer", cost_label="1600g", owned=False),
                ),
            ),
            CountdownTimersCardPayload(
                title="关键倒计时",
                timers=(
                    CountdownTimerEntry(
                        timer_id="roshan",
                        label="肉山复活窗口",
                        duration_seconds=480,
                        started_at_epoch=1766430000.0,
                        tone="warning",
                    ),
                ),
            ),
        )
        for card in new_cards:
            scene = OverlayScenePayload(reply_id=20, card=card)
            wire = scene.to_wire_dict()
            self.assertEqual(wire["card"]["card_type"], card.card_type)
            frame = format_sse_event(
                build_outbound_overlay_scene_event(event_id=31, scene=scene)
            )
            self.assertIn("event: overlay_scene\n", frame)


class TestControllerEmitOverlayScene(unittest.IsolatedAsyncioTestCase):
    async def test_emit_overlay_scene_broadcasts_persists_history_and_skips_cancelled(self) -> None:
        controller = SessionController(
            settings_loader=lambda: Settings(_env_file=None),
        )
        stream = controller.subscribe_sse()
        _initial_snapshot = await asyncio.wait_for(stream.__anext__(), timeout=1.0)

        controller._emit_controller_session_event(
            UserQuestionEvent(
                question_id=1,
                text="下件买啥？",
                tier="agent",
                frame_sequence=12,
                timestamp_epoch=1766430300.0,
            )
        )
        controller._emit_controller_session_event(
            ReplyStartedEvent(
                reply_id=7,
                route=ModelRoute.TACTICAL_ADVICE,
                tier="agent",
                frame_sequence=12,
                timestamp_epoch=1766430300.2,
                origin=ReplyOrigin.AGENT_CHAT,
                question_id=1,
            )
        )
        scene = OverlayScenePayload(
            reply_id=7,
            question_id=1,
            game_slug="dota-2",
            card=ItemRecommendationCardPayload(
                title="立刻补 BKB",
                items=(RecommendedItemEntry(name="BKB", category="defense", status="buy_now"),),
            ),
        )
        outbound = controller.emit_overlay_scene(scene)
        self.assertIsNotNone(outbound)
        assert outbound is not None
        self.assertEqual(outbound.event_type, "overlay_scene")

        controller._emit_controller_session_event(
            ReplyCompletedEvent(
                reply_id=7,
                route=ModelRoute.TACTICAL_ADVICE,
                tier="agent",
                frame_sequence=12,
                timestamp_epoch=1766430300.8,
                origin=ReplyOrigin.AGENT_CHAT,
                question_id=1,
                result=ReplyResult(
                    text="先买 BKB。",
                    model="fake",
                    ttft_s=0.1,
                    total_s=0.2,
                    input_tokens=10,
                    output_tokens=5,
                    reasoning_tokens=0,
                ),
            )
        )

        # History snapshot must preserve overlay_scene attached to r-7.
        snapshot = controller.snapshot_payload()
        reply_item = next(
            entry for entry in snapshot["chat_history"] if entry["item_id"] == "r-7"
        )
        self.assertIsNotNone(reply_item["overlay_scene"])
        self.assertEqual(reply_item["overlay_scene"]["card"]["title"], "立刻补 BKB")

        # Cancelled reply ID must suppress late overlay_scene emission.
        controller._cancelled_agent_reply_ids.add(99)
        late_scene = OverlayScenePayload(
            reply_id=99,
            card=TacticalQuickCardPayload(
                headline="Late card",
                bullets=(TacticalQuickBullet(text="Should be ignored"),),
            ),
        )
        self.assertIsNone(controller.emit_overlay_scene(late_scene))

        await stream.aclose()
        await controller.shutdown()


if __name__ == "__main__":
    unittest.main()
