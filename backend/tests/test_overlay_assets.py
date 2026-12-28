"""Offline unit tests for Smart Overlay vision crops, 3-tier asset resolver, and scene builders."""

from __future__ import annotations

import json
import tempfile
import unittest
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.engines.base import EngineEvent, EngineRequest, ReplyDone, ReplyResult
from app.overlay import (
    IconAssetResolver,
    ItemRecommendationCardPayload,
    OverlayScenePayload,
    RecommendedItemEntry,
    SpatialAnnotation,
    build_deterministic_overlay_scene_for_direct_ask,
    crop_cursor_roi_jpeg,
    encode_crop_data_url,
    extract_grounded_boxes_with_engine,
)
from app.overlay.assets import infer_semantic_category, normalize_asset_alias


def _make_sample_png_bytes(width: int = 32, height: int = 32) -> bytes:
    image = np.full((height, width, 3), (40, 180, 90), dtype=np.uint8)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    return encoded.tobytes()


class _StaticJsonEngine:
    def __init__(self, json_text: str) -> None:
        self._json_text = json_text
        self.requests: list[EngineRequest] = []

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        self.requests.append(request)
        yield ReplyDone(
            result=ReplyResult(
                text=self._json_text,
                model="fake-utility-model",
                ttft_s=0.05,
                total_s=0.1,
                input_tokens=100,
                output_tokens=40,
                reasoning_tokens=0,
            )
        )

    async def aclose(self) -> None:
        return None


class TestOverlayVisionAndAssets(unittest.IsolatedAsyncioTestCase):
    def test_crop_data_url_and_cursor_roi(self) -> None:
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        frame[100:200, 300:420] = (0, 255, 0)

        crop_url = encode_crop_data_url(frame, (250, 450, 560, 680), max_side=96)
        self.assertIsNotNone(crop_url)
        assert crop_url is not None
        self.assertTrue(crop_url.startswith("data:image/jpeg;base64,"))

        roi_result = crop_cursor_roi_jpeg(frame, (0.5, 0.5), roi_fraction=0.35)
        self.assertIsNotNone(roi_result)
        assert roi_result is not None
        roi_bytes, roi_box = roi_result
        self.assertGreater(len(roi_bytes), 200)
        self.assertEqual(len(roi_box), 4)

    def test_alias_and_category_helpers(self) -> None:
        self.assertEqual(normalize_asset_alias("Black King Bar"), "blackkingbar")
        self.assertEqual(infer_semantic_category("Black King Bar", "魔免"), "defense")
        self.assertEqual(infer_semantic_category("点金手", "经济"), "economy")
        self.assertEqual(infer_semantic_category("神秘武器", "暴击输出"), "weapon")

    async def test_three_tier_asset_resolution_cache_and_failure_safety(self) -> None:
        png_bytes = _make_sample_png_bytes()
        fetch_calls: list[str] = []

        async def _fake_fetcher(url: str, _timeout: float) -> tuple[int, str, bytes] | None:
            fetch_calls.append(url)
            if "bkb.png" in url:
                return (200, "image/png; charset=binary", png_bytes)
            if "blink.png" in url:
                return (404, "text/html", b"not found")
            return (200, "text/html", b"<html>not an image</html>")

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            games_dir = root / "games"
            custom_map_path = games_dir / "the-bazaar" / "item_icons.json"
            custom_map_path.parent.mkdir(parents=True, exist_ok=True)
            custom_map_path.write_text(
                json.dumps({"Golden Katana": "https://cdn.example/katana.png"}),
                encoding="utf-8",
            )

            resolver = IconAssetResolver(
                cache_directory=root / "cache",
                games_directory=games_dir,
                http_fetcher=_fake_fetcher,
            )
            fake_frame = np.full((180, 320, 3), (20, 60, 140), dtype=np.uint8)

            # Tier 1: live screen crop takes top priority with zero network call.
            cropped = await resolver.resolve_item_icon(
                name="Black King Bar",
                game_slug="dota-2",
                crop_box_2d=(100, 100, 300, 300),
                live_frame_bgr=fake_frame,
            )
            self.assertEqual(cropped.asset_source, "screen_crop")
            self.assertTrue((cropped.icon_src or "").startswith("data:image/jpeg;base64,"))
            self.assertEqual(len(fetch_calls), 0)

            # Tier 2: verified HTTP 200 image is fetched once and then served from disk cache.
            fetched = await resolver.resolve_item_icon(
                name="黑皇杖",
                game_slug="dota-2",
                allow_network=True,
            )
            self.assertEqual(fetched.asset_source, "catalog_cache")
            self.assertTrue((fetched.icon_src or "").startswith("data:image/png;base64,"))
            self.assertEqual(len(fetch_calls), 1)

            cached_again = await resolver.resolve_item_icon(
                name="BKB",
                game_slug="dota-2",
                allow_network=False,
            )
            self.assertEqual(cached_again.asset_source, "catalog_cache")
            self.assertEqual(len(fetch_calls), 1)

            # Tier 3: 404 or non-image content-type degrades safely to semantic_badge.
            fallback_404 = await resolver.resolve_item_icon(
                name="Blink Dagger",
                game_slug="dota-2",
                allow_network=True,
            )
            self.assertEqual(fallback_404.asset_source, "semantic_badge")
            self.assertIsNone(fallback_404.icon_src)

            fallback_html = await resolver.resolve_item_icon(
                name="Golden Katana",
                game_slug="the-bazaar",
                allow_network=True,
            )
            self.assertEqual(fallback_html.asset_source, "semantic_badge")
            self.assertIsNone(fallback_html.icon_src)

    async def test_hydrate_scene_grounding_and_zero_llm_direct_ask(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            resolver = IconAssetResolver(
                cache_directory=Path(temporary_directory) / "cache",
                games_directory=Path(temporary_directory) / "games",
            )
            frame = np.full((180, 320, 3), (30, 80, 120), dtype=np.uint8)

            engine = _StaticJsonEngine(
                json.dumps(
                    {
                        "annotations": [
                            {
                                "target": "Black King Bar",
                                "label": "购买 BKB",
                                "box_2d": [700, 800, 780, 900],
                                "style": "pulse_ring",
                                "tone": "recommend",
                            }
                        ]
                    },
                    ensure_ascii=False,
                )
            )
            located = await extract_grounded_boxes_with_engine(
                frame,
                ["Black King Bar"],
                model_engine=engine,
                language="zh-CN",
            )
            self.assertEqual(len(located), 1)
            self.assertEqual(located[0].box_2d, (700, 800, 780, 900))
            self.assertEqual(engine.requests[0].tier, "medium")

            scene = OverlayScenePayload(
                reply_id=4,
                question_id=2,
                game_slug="dota-2",
                card=ItemRecommendationCardPayload(
                    title="下件装备",
                    items=(RecommendedItemEntry(name="购买 BKB", category="defense"),),
                ),
                annotations=tuple(located),
            )
            hydrated = await resolver.hydrate_overlay_scene(
                scene,
                live_frame_bgr=frame,
                game_slug="dota-2",
                allow_network=False,
            )
            self.assertIsNotNone(hydrated.preview_thumbnail_src)
            assert hydrated.card is not None and hydrated.card.card_type == "item_recommendation"
            # Matched annotation label -> cropped directly from live frame!
            self.assertEqual(hydrated.card.items[0].asset_source, "screen_crop")

            # Deterministic direct-ask builder matches Dota 2 items with ZERO LLM calls.
            direct_scene = await build_deterministic_overlay_scene_for_direct_ask(
                reply_id=9,
                question_id=5,
                game_slug="dota-2",
                question_text="下件装备买什么？",
                reply_text="先做 BKB，后面再考虑分身斧或蝴蝶。",
                resolver=resolver,
                language="zh-CN",
                allow_network=False,
            )
            self.assertIsNotNone(direct_scene)
            assert direct_scene is not None and direct_scene.card is not None
            assert direct_scene.card.card_type == "item_recommendation"
            self.assertEqual(
                [item.name for item in direct_scene.card.items],
                ["黑皇杖", "分身斧", "蝴蝶"],
            )

            # Non-item question returns None cleanly.
            self.assertIsNone(
                await build_deterministic_overlay_scene_for_direct_ask(
                    reply_id=10,
                    question_id=6,
                    game_slug="dota-2",
                    question_text="现在能打肉山吗？",
                    reply_text="可以先去插个眼看视野。",
                    resolver=resolver,
                )
            )


if __name__ == "__main__":
    unittest.main()
