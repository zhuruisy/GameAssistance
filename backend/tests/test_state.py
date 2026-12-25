"""Offline unit tests for ``app.state`` and the engine ``utility`` tier."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.config import Settings
from app.engines.base import EngineRequest, ReplyDone, TextDelta
from app.engines.gemini import GeminiEngine, default_thinking_for, minimal_thinking_for
from app.engines.openai_responses import OpenAIResponsesEngine
from app.state import (
    ANTI_ANCHORING_NOTICE,
    DEFAULT_GAME_SLUG,
    DEFAULT_MAX_NOTES_CHARS,
    DEFAULT_STATE_TEMPLATE_MARKDOWN,
    MAX_SLUG_LENGTH,
    GameProfile,
    HudRegionSpec,
    MatchState,
    StateField,
    StateSource,
    atomic_write_text,
    load_game_profile,
    parse_hud_regions_json,
    save_hud_regions_json,
    save_match_state,
    slugify_game_name,
)


class TestSlugifyGameName(unittest.TestCase):
    def test_standard_english_titles(self) -> None:
        self.assertEqual(slugify_game_name("The Bazaar"), "the-bazaar")
        self.assertEqual(slugify_game_name("Black Myth: Wukong"), "black-myth-wukong")
        self.assertEqual(
            slugify_game_name("Counter-Strike 2: Live!"),
            "counter-strike-2-live",
        )
        self.assertEqual(slugify_game_name("  Dota   2  "), "dota-2")

    def test_accented_latin_characters_normalize_to_ascii(self) -> None:
        self.assertEqual(slugify_game_name("Pokémon Scarlet"), "pokemon-scarlet")

    def test_non_ascii_or_empty_falls_back_to_default(self) -> None:
        self.assertEqual(slugify_game_name("黑神话：悟空"), DEFAULT_GAME_SLUG)
        self.assertEqual(slugify_game_name(""), DEFAULT_GAME_SLUG)
        self.assertEqual(slugify_game_name("   !!!   "), DEFAULT_GAME_SLUG)

    def test_windows_reserved_device_names_are_prefixed(self) -> None:
        self.assertEqual(slugify_game_name("CON"), "game-con")
        self.assertEqual(slugify_game_name("nul"), "game-nul")
        self.assertEqual(slugify_game_name("COM1"), "game-com1")

    def test_overly_long_titles_are_truncated_cleanly(self) -> None:
        long_title = "Very Long Game Window Title " * 5
        slug = slugify_game_name(long_title)
        self.assertLessEqual(len(slug), MAX_SLUG_LENGTH)
        self.assertFalse(slug.endswith("-"))


class TestLoadGameProfile(unittest.TestCase):
    def test_missing_directory_uses_defaults_without_creating_folders(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            games_root = Path(temporary_directory)
            profile = load_game_profile("The Bazaar", games_directory=games_root)

            self.assertIsInstance(profile, GameProfile)
            self.assertEqual(profile.game_slug, "the-bazaar")
            self.assertEqual(profile.directory, games_root / "the-bazaar")
            self.assertFalse(profile.directory.exists())
            self.assertIsNone(profile.wiki_markdown)
            self.assertEqual(
                profile.state_template_markdown,
                DEFAULT_STATE_TEMPLATE_MARKDOWN,
            )
            self.assertFalse(profile.has_custom_wiki)
            self.assertFalse(profile.has_custom_template)
            self.assertEqual(
                profile.current_state_markdown_path,
                games_root / "the-bazaar" / "current_state.md",
            )
            self.assertEqual(
                profile.current_state_json_path,
                games_root / "the-bazaar" / "current_state.json",
            )

    def test_loads_custom_wiki_and_template_when_present(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            games_root = Path(temporary_directory)
            game_directory = games_root / "the-bazaar"
            game_directory.mkdir()
            (game_directory / "wiki.md").write_text(
                "\n# The Bazaar\n商店卡片无名称，需看弹窗。\n",
                encoding="utf-8",
            )
            (game_directory / "state_template.md").write_text(
                "- Day\n- Gold\n- Board\n",
                encoding="utf-8",
            )

            profile = load_game_profile("The Bazaar", games_directory=games_root)

            self.assertTrue(profile.has_custom_wiki)
            self.assertTrue(profile.has_custom_template)
            self.assertEqual(
                profile.wiki_markdown,
                "# The Bazaar\n商店卡片无名称，需看弹窗。",
            )
            self.assertEqual(profile.state_template_markdown, "- Day\n- Gold\n- Board")

    def test_whitespace_only_files_fall_back_safely(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            games_root = Path(temporary_directory)
            game_directory = games_root / "dota-2"
            game_directory.mkdir()
            (game_directory / "wiki.md").write_text("   \n\t  ", encoding="utf-8")
            (game_directory / "state_template.md").write_text("\n", encoding="utf-8")

            profile = load_game_profile("Dota 2", games_directory=games_root)

            self.assertIsNone(profile.wiki_markdown)
            self.assertFalse(profile.has_custom_wiki)
            self.assertFalse(profile.has_custom_template)
            self.assertEqual(
                profile.state_template_markdown,
                DEFAULT_STATE_TEMPLATE_MARKDOWN,
            )

    def test_profile_is_immutable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            profile = load_game_profile(
                "The Bazaar", games_directory=Path(temporary_directory)
            )
            with self.assertRaises(FrozenInstanceError):
                profile.game_slug = "other"  # type: ignore[misc]


class TestMatchStateStructuredFields(unittest.TestCase):
    def test_state_source_enum_priority_and_json_serialization(self) -> None:
        self.assertGreater(StateSource.LOG.priority, StateSource.OCR.priority)
        self.assertGreater(StateSource.OCR.priority, StateSource.DECISION.priority)
        self.assertGreater(StateSource.DECISION.priority, StateSource.VISION.priority)
        self.assertEqual(StateSource.OCR, "ocr")
        self.assertEqual(str(StateSource.OCR), "ocr")
        self.assertIs(StateSource("ocr"), StateSource.OCR)
        self.assertEqual(
            json.dumps({"source": StateSource.OCR}),
            '{"source": "ocr"}',
        )

    def test_set_field_creates_and_preserves_label_and_tracks_changes(self) -> None:
        state = MatchState(game_slug="The Bazaar")
        self.assertEqual(state.game_slug, "the-bazaar")

        written = state.set_field(
            "gold",
            15,
            label="Gold",
            source=StateSource.OCR,
            frame_sequence=10,
            updated_at=100.0,
            updated_at_epoch=1700000100.0,
        )
        self.assertTrue(written)
        first = state.get_field("gold")
        self.assertIsNotNone(first)
        assert first is not None
        self.assertEqual(first.value, 15)
        self.assertEqual(first.label, "Gold")
        self.assertIs(first.source, StateSource.OCR)
        self.assertFalse(first.has_previous_value)
        self.assertIsNone(first.previous_value)

        # Updating with a new value omits label -> preserves "Gold" and records previous_value=15.
        written_second = state.set_field(
            "gold",
            9,
            source=StateSource.OCR,
            frame_sequence=12,
            updated_at=105.0,
            updated_at_epoch=1700000105.0,
        )
        self.assertTrue(written_second)
        second = state.get_field("gold")
        assert second is not None
        self.assertEqual(second.value, 9)
        self.assertEqual(second.label, "Gold")
        self.assertTrue(second.has_previous_value)
        self.assertEqual(second.previous_value, 15)

        # Refreshing with the same value clears previous_value so old deltas do not linger.
        written_third = state.set_field(
            "gold",
            9,
            source=StateSource.OCR,
            frame_sequence=14,
            updated_at=110.0,
            updated_at_epoch=1700000110.0,
        )
        self.assertTrue(written_third)
        third = state.get_field("gold")
        assert third is not None
        self.assertEqual(third.value, 9)
        self.assertFalse(third.has_previous_value)
        self.assertIsNone(third.previous_value)

    def test_source_precedence_blocks_downgrade_unless_forced(self) -> None:
        state = MatchState(game_slug="the-bazaar")
        self.assertTrue(
            state.set_field(
                "gold",
                15,
                label="Gold",
                source=StateSource.OCR,
                frame_sequence=5,
                updated_at=50.0,
                updated_at_epoch=1700000050.0,
            )
        )

        # Lower-priority sources (vision, decision) must be rejected.
        self.assertFalse(
            state.set_field("gold", 99, source=StateSource.VISION, frame_sequence=6)
        )
        self.assertFalse(
            state.set_field(
                "gold",
                99,
                source=StateSource.DECISION,
                frame_sequence=7,
                confidence=0.99,
            )
        )
        current = state.get_field("gold")
        assert current is not None
        self.assertEqual(current.value, 15)
        self.assertIs(current.source, StateSource.OCR)

        # Higher-priority source (log) succeeds and upgrades authority.
        self.assertTrue(
            state.set_field("gold", 9, source=StateSource.LOG, frame_sequence=8)
        )
        upgraded = state.get_field("gold")
        assert upgraded is not None
        self.assertEqual(upgraded.value, 9)
        self.assertIs(upgraded.source, StateSource.LOG)
        self.assertTrue(upgraded.has_previous_value)
        self.assertEqual(upgraded.previous_value, 15)

        # Lower-priority write can only override when force=True.
        self.assertTrue(
            state.set_field(
                "gold",
                12,
                source=StateSource.VISION,
                frame_sequence=9,
                force=True,
            )
        )
        forced = state.get_field("gold")
        assert forced is not None
        self.assertEqual(forced.value, 12)
        self.assertIs(forced.source, StateSource.VISION)
        self.assertEqual(forced.previous_value, 9)

    def test_confidence_gate_rejects_low_or_missing_confidence(self) -> None:
        state = MatchState(game_slug="dota-2")

        # Below threshold -> rejected.
        self.assertFalse(
            state.set_field(
                "gameplay_active",
                True,
                label="Gameplay Active",
                source=StateSource.DECISION,
                frame_sequence=1,
                confidence=0.65,
                min_confidence=0.70,
            )
        )
        # Missing confidence when min_confidence is demanded -> rejected.
        self.assertFalse(
            state.set_field(
                "gameplay_active",
                True,
                label="Gameplay Active",
                source=StateSource.DECISION,
                frame_sequence=2,
                confidence=None,
                min_confidence=0.70,
            )
        )
        self.assertIsNone(state.get_field("gameplay_active"))

        # Meeting threshold -> accepted.
        self.assertTrue(
            state.set_field(
                "gameplay_active",
                True,
                label="Gameplay Active",
                source=StateSource.DECISION,
                frame_sequence=3,
                confidence=0.70,
                min_confidence=0.70,
            )
        )
        field_record = state.get_field("gameplay_active")
        assert field_record is not None
        self.assertTrue(field_record.value)
        self.assertEqual(field_record.confidence, 0.70)

    def test_bool_and_int_values_are_distinguished_in_change_tracking(self) -> None:
        state = MatchState()
        state.set_field("flag", 0, source=StateSource.DECISION, frame_sequence=1)
        state.set_field("flag", False, source=StateSource.DECISION, frame_sequence=2)
        updated = state.get_field("flag")
        assert updated is not None
        self.assertTrue(updated.has_previous_value)
        self.assertEqual(updated.previous_value, 0)
        self.assertIs(updated.value, False)

    def test_state_field_is_immutable_and_instances_do_not_share_dicts(self) -> None:
        first_state = MatchState()
        second_state = MatchState()
        first_state.set_field(
            "phase", "shop", source=StateSource.DECISION, frame_sequence=1
        )

        self.assertIsNone(second_state.get_field("phase"))
        stored = first_state.get_field("phase")
        assert stored is not None
        with self.assertRaises(FrozenInstanceError):
            stored.value = "combat"  # type: ignore[misc]

    def test_invalid_inputs_raise_value_error(self) -> None:
        state = MatchState()
        with self.assertRaises(ValueError):
            state.set_field("   ", 1, source=StateSource.OCR, frame_sequence=1)
        with self.assertRaises(ValueError):
            state.set_field("gold", 1, source="magic", frame_sequence=1)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            state.set_field("gold", 1, source=StateSource.OCR, frame_sequence=-1)
        with self.assertRaises(ValueError):
            state.set_field(
                "gold", 1, source=StateSource.DECISION, frame_sequence=1, confidence=1.5
            )
        with self.assertRaises(ValueError):
            state.set_field(
                "gold",
                1,
                source=StateSource.DECISION,
                frame_sequence=1,
                confidence=float("nan"),
            )
        with self.assertRaises(ValueError):
            state.set_field(
                "gold",
                1,
                source=StateSource.DECISION,
                frame_sequence=1,
                min_confidence=-0.1,
            )
        with self.assertRaises(ValueError):
            StateField(
                value=1,
                label="Gold",
                source=StateSource.OCR,
                updated_at=1.0,
                updated_at_epoch=1.0,
                frame_sequence=1,
                confidence=True,  # type: ignore[arg-type]
            )


class TestMatchStateNotes(unittest.TestCase):
    def test_initial_notes_defaults(self) -> None:
        state = MatchState(game_slug="The Bazaar")
        self.assertEqual(state.notes_markdown, "")
        self.assertIsNone(state.notes_updated_at)
        self.assertIsNone(state.notes_updated_at_epoch)
        self.assertIsNone(state.notes_frame_sequence)
        self.assertEqual(state.max_notes_chars, DEFAULT_MAX_NOTES_CHARS)

    def test_update_notes_overwrites_normalizes_and_leaves_structured_fields_intact(
        self,
    ) -> None:
        state = MatchState(game_slug="the-bazaar")
        state.set_field(
            "gold", 15, label="Gold", source=StateSource.OCR, frame_sequence=1
        )

        stored_first = state.update_notes(
            "\r\n- 阶段：商店\r\n- 棋盘：空\r\n  ",
            frame_sequence=2,
            updated_at=20.0,
            updated_at_epoch=1700000020.0,
        )
        self.assertEqual(stored_first, "- 阶段：商店\n- 棋盘：空")
        self.assertEqual(state.notes_markdown, "- 阶段：商店\n- 棋盘：空")
        self.assertEqual(state.notes_frame_sequence, 2)
        self.assertEqual(state.notes_updated_at, 20.0)
        self.assertEqual(state.notes_updated_at_epoch, 1700000020.0)

        # Second call overwrites completely (never appends).
        stored_second = state.update_notes(
            "- 阶段：战斗中",
            frame_sequence=5,
            updated_at=25.0,
            updated_at_epoch=1700000025.0,
        )
        self.assertEqual(stored_second, "- 阶段：战斗中")
        self.assertEqual(state.notes_markdown, "- 阶段：战斗中")
        self.assertEqual(state.notes_frame_sequence, 5)

        # Structured field must remain completely untouched.
        gold_field = state.get_field("gold")
        assert gold_field is not None
        self.assertEqual(gold_field.value, 15)
        self.assertIs(gold_field.source, StateSource.OCR)

    def test_update_notes_truncates_at_newline_boundary_when_nearby(self) -> None:
        state = MatchState(max_notes_chars=30)
        multiline_notes = (
            "- 第一行内容很完整\n"
            "- 第二行内容也很完整\n"
            "- 第三行超出上限很多很多很多"
        )
        stored = state.update_notes(multiline_notes, frame_sequence=3)

        self.assertLessEqual(len(stored), 30)
        self.assertTrue(stored.endswith("..."))
        self.assertEqual(stored, "- 第一行内容很完整\n- 第二行内容也很完整...")

    def test_update_notes_truncates_single_long_line_and_tiny_limits(self) -> None:
        state = MatchState(max_notes_chars=15)
        stored = state.update_notes("A" * 50, frame_sequence=1)
        self.assertEqual(len(stored), 15)
        self.assertEqual(stored, "A" * 12 + "...")

        tiny_state = MatchState(max_notes_chars=2)
        tiny_stored = tiny_state.update_notes("ABCDEF", frame_sequence=1)
        self.assertEqual(tiny_stored, "AB")

    def test_initial_notes_enforces_cap_and_validation_rejects_bad_values(self) -> None:
        state = MatchState(notes_markdown="X" * 30, max_notes_chars=10)
        self.assertEqual(state.notes_markdown, "X" * 7 + "...")

        with self.assertRaises(ValueError):
            MatchState(max_notes_chars=0)
        with self.assertRaises(ValueError):
            MatchState(max_notes_chars=-10)
        with self.assertRaises(ValueError):
            MatchState(max_notes_chars=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            MatchState(notes_frame_sequence=-1)
        with self.assertRaises(ValueError):
            state.update_notes("ok", frame_sequence=-1)


class TestMatchStateRenderAndPersistence(unittest.TestCase):
    def test_render_empty_state_includes_anti_anchoring_and_placeholders(self) -> None:
        state = MatchState(game_slug="The Bazaar")
        rendered = state.render_context_markdown(now_monotonic=100.0)

        self.assertIn("# Current Match State (`the-bazaar`)", rendered)
        self.assertIn(ANTI_ANCHORING_NOTICE, rendered)
        self.assertIn("## Structured State\n_No structured fields recorded yet._", rendered)
        self.assertIn("## Visual Situation Notes\n_No visual notes recorded yet._", rendered)
        self.assertTrue(rendered.endswith("\n"))

    def test_render_populated_state_formats_deltas_sources_and_clamped_ages(self) -> None:
        state = MatchState(game_slug="the-bazaar")
        state.set_field(
            "gameplay_active",
            True,
            label="Gameplay Active",
            source=StateSource.DECISION,
            frame_sequence=42,
            confidence=0.98,
            updated_at=98.0,
            updated_at_epoch=1700000098.0,
        )
        state.set_field(
            "gold",
            15,
            label="Gold",
            source=StateSource.OCR,
            frame_sequence=38,
            updated_at=90.0,
            updated_at_epoch=1700000090.0,
        )
        state.set_field(
            "gold",
            9,
            source=StateSource.OCR,
            frame_sequence=40,
            updated_at=95.0,
            updated_at_epoch=1700000095.0,
        )
        state.update_notes(
            "- 阶段：第 1 天商店\n- 场上：摇钱树",
            frame_sequence=39,
            updated_at=92.0,
            updated_at_epoch=1700000092.0,
        )

        rendered = state.render_context_markdown(now_monotonic=100.0)
        self.assertIn(
            "- **Gameplay Active** (`gameplay_active`): `True` "
            "[source: decision, conf: 0.98, updated 2s ago, frame #42]",
            rendered,
        )
        self.assertIn(
            "- **Gold** (`gold`): `9` (was `15`) "
            "[source: ocr, updated 5s ago, frame #40]",
            rendered,
        )
        self.assertIn("_Updated 8s ago (frame #39)_", rendered)
        self.assertIn("- 阶段：第 1 天商店\n- 场上：摇钱树", rendered)

        # Future updated_at clamps age safely to 0s ago instead of negative numbers.
        clamped = state.render_context_markdown(now_monotonic=80.0)
        self.assertIn("updated 0s ago", clamped)
        self.assertIn("_Updated 0s ago (frame #39)_", clamped)

    def test_to_dict_serializes_cleanly_to_json(self) -> None:
        state = MatchState(game_slug="Dota 2")
        state.set_field(
            "gameplay_active",
            True,
            label="Gameplay Active",
            source=StateSource.DECISION,
            frame_sequence=12,
            confidence=0.95,
            updated_at=100.0,
            updated_at_epoch=1700000100.0,
        )
        state.update_notes(
            "- 中路交火后回泉水补给",
            frame_sequence=12,
            updated_at=100.0,
            updated_at_epoch=1700000100.0,
        )

        payload = state.to_dict(now_monotonic=104.0)
        encoded = json.dumps(payload, ensure_ascii=False)
        decoded = json.loads(encoded)

        self.assertEqual(decoded["game_slug"], "dota-2")
        field_entry = decoded["structured_fields"]["gameplay_active"]
        self.assertEqual(field_entry["value"], True)
        self.assertEqual(field_entry["source"], "decision")
        self.assertEqual(field_entry["priority"], 2)
        self.assertEqual(field_entry["age_seconds"], 4)
        self.assertIsNotNone(field_entry["updated_at_iso"])
        self.assertEqual(decoded["notes"]["markdown"], "- 中路交火后回泉水补给")
        self.assertEqual(decoded["notes"]["age_seconds"], 4)

    def test_save_match_state_creates_directory_and_writes_both_files_atomically(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            games_root = Path(temporary_directory)
            profile = load_game_profile("The Bazaar", games_directory=games_root)
            self.assertFalse(profile.directory.exists())

            state = MatchState(game_slug=profile.game_slug)
            state.set_field(
                "gameplay_active",
                True,
                label="Gameplay Active",
                source=StateSource.DECISION,
                frame_sequence=7,
                confidence=0.99,
                updated_at=50.0,
                updated_at_epoch=1700000050.0,
            )
            state.update_notes(
                "- 商店：摇钱树 6 金，蓝鸟 2 金",
                frame_sequence=7,
                updated_at=50.0,
                updated_at_epoch=1700000050.0,
            )

            markdown_path, json_path = save_match_state(
                state, profile, now_monotonic=53.0
            )

            self.assertEqual(markdown_path, profile.current_state_markdown_path)
            self.assertEqual(json_path, profile.current_state_json_path)
            self.assertTrue(markdown_path.is_file())
            self.assertTrue(json_path.is_file())

            markdown_text = markdown_path.read_text(encoding="utf-8")
            self.assertIn("商店：摇钱树 6 金，蓝鸟 2 金", markdown_text)
            self.assertIn("updated 3s ago", markdown_text)

            json_data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(json_data["game_slug"], "the-bazaar")
            self.assertEqual(
                json_data["structured_fields"]["gameplay_active"]["age_seconds"], 3
            )

            # No leftover temp files should remain after atomic save.
            remaining_files = sorted(path.name for path in profile.directory.iterdir())
            self.assertEqual(
                remaining_files, ["current_state.json", "current_state.md"]
            )

    def test_atomic_write_cleans_up_temp_file_and_preserves_target_on_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            target = Path(temporary_directory) / "current_state.md"
            atomic_write_text(target, "old-good-content\n")

            with patch("app.state.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    atomic_write_text(target, "new-broken-content\n")

            # Existing target remains untouched and no .tmp files leak.
            self.assertEqual(target.read_text(encoding="utf-8"), "old-good-content\n")
            leftovers = list(Path(temporary_directory).glob("*.tmp"))
            self.assertEqual(leftovers, [])


class TestEngineFourTierMapping(unittest.TestCase):
    def test_slim_state_defaults_and_anti_volatile_template(self) -> None:
        self.assertEqual(DEFAULT_MAX_NOTES_CHARS, 550)
        self.assertIn("阶段与定位", DEFAULT_STATE_TEMPLATE_MARKDOWN)
        self.assertIn("己方装备与状态", DEFAULT_STATE_TEMPLATE_MARKDOWN)
        self.assertIn("敌方核心威胁", DEFAULT_STATE_TEMPLATE_MARKDOWN)
        self.assertIn("不写秒表", DEFAULT_STATE_TEMPLATE_MARKDOWN)
        self.assertIn("FPS/Ping", DEFAULT_STATE_TEMPLATE_MARKDOWN)

    def test_gemini_four_tier_defaults_and_overrides(self) -> None:
        engine = GeminiEngine("dummy-key")
        self.assertEqual(
            engine._config_for_tier("utility"),
            ("gemini-4-helium", "high", "minimal"),
        )
        self.assertEqual(
            engine._config_for_tier("fast"),
            ("gemini-3.6-flash", "high", "minimal"),
        )
        self.assertEqual(
            engine._config_for_tier("medium"),
            ("gemini-4-helium", "high", "low"),
        )
        self.assertEqual(
            engine._config_for_tier("strong"),
            ("gemini-4-neon", "high", "low"),
        )

        # Thinking defaults and fallbacks stay accurate across families.
        self.assertEqual(default_thinking_for("gemini-3.6-flash"), "minimal")
        self.assertEqual(default_thinking_for("gemini-4-helium"), "low")
        self.assertEqual(minimal_thinking_for("gemini-4-helium"), "minimal")
        self.assertEqual(minimal_thinking_for("gemini-3.5-flash-lite"), "minimal")
        self.assertEqual(minimal_thinking_for("gemini-4-hydrogen"), "low")
        self.assertEqual(minimal_thinking_for("gemini-3.8-flash"), "low")

        # Settings environment overrides flow cleanly into all 4 tiers.
        env_overrides = {
            "GEMINI_API_KEY": "fake-gemini-key",
            "GEMINI_MODEL": "gemini-3.6-flash",
            "GEMINI_UTILITY_MODEL": "gemini-3.5-flash-lite",
            "GEMINI_MEDIUM_MODEL": "gemini-4-helium",
            "GEMINI_STRONG_MODEL": "gemini-4-neon",
            "GEMINI_MEDIA_RESOLUTION": "medium",
            "GEMINI_MEDIUM_MEDIA_RESOLUTION": "high",
            "GEMINI_STRONG_MEDIA_RESOLUTION": "ultra_high",
            "GEMINI_FAST_THINKING": "minimal",
            "GEMINI_UTILITY_THINKING": "minimal",
            "GEMINI_MEDIUM_THINKING": "low",
            "GEMINI_STRONG_THINKING": "medium",
        }
        with patch.dict(os.environ, env_overrides, clear=True):
            settings = Settings(_env_file=None)
        from_settings = GeminiEngine.from_settings(settings)
        self.assertEqual(
            from_settings._config_for_tier("fast"),
            ("gemini-3.6-flash", "medium", "minimal"),
        )
        self.assertEqual(
            from_settings._config_for_tier("utility"),
            ("gemini-3.5-flash-lite", "medium", "minimal"),
        )
        self.assertEqual(
            from_settings._config_for_tier("medium"),
            ("gemini-4-helium", "high", "low"),
        )
        self.assertEqual(
            from_settings._config_for_tier("strong"),
            ("gemini-4-neon", "ultra_high", "medium"),
        )

    def test_gemini_stream_forwards_max_output_tokens_and_omits_gemma_resolution(
        self,
    ) -> None:
        recorded_calls: list[dict[str, object]] = []

        async def fake_generate_content_stream(
            *, model: str, contents: object, config: object
        ) -> object:
            recorded_calls.append(
                {"model": model, "contents": contents, "config": config}
            )

            async def _gen() -> object:
                yield SimpleNamespace(
                    prompt_feedback=None,
                    text="漂亮！",
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=120,
                        candidates_token_count=4,
                        thoughts_token_count=0,
                        cached_content_token_count=0,
                        prompt_tokens_details=[],
                    ),
                    model_version=model,
                    candidates=[SimpleNamespace(finish_reason=None)],
                )

            return _gen()

        async def _run() -> None:
            engine = GeminiEngine("dummy-key")
            with patch.object(
                engine._client.aio.models,
                "generate_content_stream",
                side_effect=fake_generate_content_stream,
            ):
                events = [
                    event
                    async for event in engine.stream(
                        EngineRequest(
                            instructions="sys",
                            text="hi",
                            images=[b"\xff\xd8fake\xff\xd9"],
                            tier="fast",
                            max_output_tokens=120,
                        )
                    )
                ]
            self.assertIsInstance(events[0], TextDelta)
            self.assertIsInstance(events[-1], ReplyDone)
            first_config = recorded_calls[0]["config"]
            self.assertEqual(first_config.max_output_tokens, 120)  # type: ignore[attr-defined]
            first_contents = recorded_calls[0]["contents"]
            self.assertIsNotNone(first_contents[0].parts[0].media_resolution)  # type: ignore[index]

            # Gemma 4 models must omit per-part media_resolution to avoid HTTP 400.
            gemma_engine = GeminiEngine("dummy-key", fast_model="gemma-4-31b-it")
            with patch.object(
                gemma_engine._client.aio.models,
                "generate_content_stream",
                side_effect=fake_generate_content_stream,
            ):
                _ = [
                    event
                    async for event in gemma_engine.stream(
                        EngineRequest(
                            instructions="sys",
                            text="hi",
                            images=[b"\xff\xd8fake\xff\xd9"],
                            tier="fast",
                        )
                    )
                ]
            gemma_contents = recorded_calls[1]["contents"]
            self.assertIsNone(gemma_contents[0].parts[0].media_resolution)  # type: ignore[index]
            self.assertIsNone(recorded_calls[1]["config"].max_output_tokens)  # type: ignore[attr-defined]

            # Gemini 4 Helium on the fast tier uses minimal thinking by default
            # and raises tiny 120-token caps so hidden thinking never triggers
            # empty FinishReason.MAX_TOKENS.
            helium_fast_engine = GeminiEngine(
                "dummy-key", fast_model="gemini-4-helium"
            )
            self.assertEqual(
                helium_fast_engine._config_for_tier("fast"),
                ("gemini-4-helium", "high", "minimal"),
            )
            with patch.object(
                helium_fast_engine._client.aio.models,
                "generate_content_stream",
                side_effect=fake_generate_content_stream,
            ):
                _ = [
                    event
                    async for event in helium_fast_engine.stream(
                        EngineRequest(
                            instructions="sys",
                            text="hi",
                            images=[b"\xff\xd8fake\xff\xd9"],
                            tier="fast",
                            max_output_tokens=120,
                        )
                    )
                ]
            self.assertEqual(
                recorded_calls[2]["config"].max_output_tokens, 1024  # type: ignore[attr-defined]
            )

            neon_fast_engine = GeminiEngine("dummy-key", fast_model="gemini-4-neon")
            self.assertEqual(
                neon_fast_engine._config_for_tier("fast"),
                ("gemini-4-neon", "high", "low"),
            )
            with patch.object(
                neon_fast_engine._client.aio.models,
                "generate_content_stream",
                side_effect=fake_generate_content_stream,
            ):
                _ = [
                    event
                    async for event in neon_fast_engine.stream(
                        EngineRequest(
                            instructions="sys",
                            text="hi",
                            images=[b"\xff\xd8fake\xff\xd9"],
                            tier="fast",
                            max_output_tokens=120,
                        )
                    )
                ]
            self.assertEqual(
                recorded_calls[3]["config"].max_output_tokens, 2048  # type: ignore[attr-defined]
            )

        asyncio.run(_run())

    def test_openai_four_tier_mapping(self) -> None:
        engine = OpenAIResponsesEngine("dummy-key")
        self.assertEqual(engine._config_for_tier("utility"), ("gpt-6-luna", "none"))
        self.assertEqual(engine._config_for_tier("fast"), ("gpt-6-luna", "none"))
        self.assertEqual(engine._config_for_tier("medium"), ("gpt-6.2-sol", "low"))
        self.assertEqual(engine._config_for_tier("strong"), ("gpt-6.2-sol", "low"))

        custom_engine = OpenAIResponsesEngine(
            "dummy-key",
            fast_model="gpt-6-luna",
            medium_model="gpt-6.1-terra",
            strong_model="gpt-6.2-sol",
        )
        self.assertEqual(
            custom_engine._config_for_tier("medium"), ("gpt-6.1-terra", "none")
        )


class TestBootstrapPriorityAndHudRegions(unittest.TestCase):
    def test_bootstrap_source_precedence_ranks_between_ocr_and_log(self) -> None:
        self.assertEqual(StateSource.VISION.priority, 1)
        self.assertEqual(StateSource.DECISION.priority, 2)
        self.assertEqual(StateSource.OCR.priority, 3)
        self.assertEqual(StateSource.BOOTSTRAP.priority, 4)
        self.assertEqual(StateSource.LOG.priority, 5)
        self.assertEqual(StateSource.BOOTSTRAP, "bootstrap")

        state = MatchState(game_slug="dota-2")
        self.assertTrue(
            state.set_field(
                "player_identity",
                "幽鬼（天辉）",
                label="玩家英雄",
                source=StateSource.BOOTSTRAP,
                frame_sequence=5,
                confidence=0.96,
            )
        )
        # VISION / DECISION / OCR cannot overwrite BOOTSTRAP.
        for lower_source in (StateSource.VISION, StateSource.DECISION, StateSource.OCR):
            self.assertFalse(
                state.set_field(
                    "player_identity",
                    "误判英雄",
                    source=lower_source,
                    frame_sequence=6,
                    confidence=0.99,
                )
            )
        # Same-authority BOOTSTRAP or LOG can update cleanly.
        self.assertTrue(
            state.set_field(
                "player_identity",
                "幽鬼（天辉，满级）",
                source=StateSource.BOOTSTRAP,
                frame_sequence=7,
                confidence=0.98,
            )
        )
        self.assertEqual(
            state.get_field("player_identity").value,  # type: ignore[union-attr]
            "幽鬼（天辉，满级）",
        )

    def test_hud_region_spec_validation_and_json_round_trip(self) -> None:
        region = HudRegionSpec(
            field_name="gold",
            label="金币",
            normalized_box=(0.84, 0.94, 0.90, 0.98),
            extraction_regex=r"\d+",
            value_type="int",
            upscale_factor=2,
            min_confidence=0.70,
        )
        self.assertEqual(
            HudRegionSpec.from_mapping(
                {
                    "field_name": "hp",
                    "label": "血量",
                    "bbox_norm": [0.43, 0.93, 0.52, 0.96],
                    "pattern": r"\d+/\d+",
                }
            ).field_name,
            "hp",
        )

        with self.assertRaises(ValueError):
            HudRegionSpec(
                field_name="bad",
                label="Bad",
                normalized_box=(0.5, 0.1, 0.4, 0.2),
                extraction_regex=r"\d+",
            )
        with self.assertRaises(ValueError):
            HudRegionSpec(
                field_name="bad_regex",
                label="Bad",
                normalized_box=(0.1, 0.1, 0.2, 0.2),
                extraction_regex="[invalid",
            )
        with self.assertRaises(ValueError):
            HudRegionSpec(
                field_name="bad_upscale",
                label="Bad",
                normalized_box=(0.1, 0.1, 0.2, 0.2),
                extraction_regex=r"\d+",
                upscale_factor=True,  # type: ignore[arg-type]
            )

        with tempfile.TemporaryDirectory() as temporary_directory:
            games_root = Path(temporary_directory)
            hud_path = games_root / "dota-2" / "hud_regions.json"
            save_hud_regions_json(hud_path, game_slug="Dota 2", regions=[region])

            profile = load_game_profile("Dota 2", games_directory=games_root)
            self.assertTrue(profile.has_hud_regions)
            self.assertEqual(profile.hud_regions_json_path, hud_path)
            self.assertEqual(len(profile.hud_regions), 1)
            self.assertEqual(profile.hud_regions[0].field_name, "gold")

            # Corrupt JSON degrades gracefully to empty tuple.
            hud_path.write_text("{not-valid-json", encoding="utf-8")
            self.assertEqual(parse_hud_regions_json(hud_path), ())
            corrupt_profile = load_game_profile("Dota 2", games_directory=games_root)
            self.assertFalse(corrupt_profile.has_hud_regions)
            self.assertEqual(corrupt_profile.hud_regions, ())

    def test_clear_fields_by_source_removes_only_matching_unkept_fields(self) -> None:
        state = MatchState(game_slug="dota-2")
        state.set_field(
            "banned_heroes",
            "炼金术士、修补匠",
            label="禁用英雄",
            source=StateSource.BOOTSTRAP,
            frame_sequence=1,
            confidence=0.92,
        )
        state.set_field(
            "player_identity",
            "幽鬼（天辉，绿血条）",
            label="玩家英雄",
            source=StateSource.BOOTSTRAP,
            frame_sequence=2,
            confidence=0.97,
        )
        state.set_field(
            "gold",
            1250,
            label="金币",
            source=StateSource.OCR,
            frame_sequence=2,
            confidence=0.99,
        )

        removed = state.clear_fields_by_source(
            StateSource.BOOTSTRAP,
            keep_fields={"player_identity"},
        )
        self.assertEqual(removed, ["banned_heroes"])
        self.assertIsNone(state.get_field("banned_heroes"))
        self.assertIsNotNone(state.get_field("player_identity"))
        self.assertIsNotNone(state.get_field("gold"))

        removed_all = state.clear_fields_by_source(StateSource.BOOTSTRAP)
        self.assertEqual(removed_all, ["player_identity"])
        self.assertIsNone(state.get_field("player_identity"))
        self.assertIsNotNone(state.get_field("gold"))


if __name__ == "__main__":
    unittest.main()
