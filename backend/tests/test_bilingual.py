"""Offline unit tests for Task 018 Step 18a bilingual support.

Covers:
1. ``app_language`` default (``"en"``), persistence, validation, and presets.
2. Bilingual prompt builders across Watch Loop, Match Bootstrap, Outer Agent,
   Wiki generation, and built-in ``MatchState`` templates.
3. Live hot-switching via ``WatchSession.set_reply_language`` and
   ``SessionController.update_settings`` + language-aware default TTS preview.
4. English-friendly ``SentenceChunker`` weighted clause splitting.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import patch

import numpy as np

from app.agent import (
    OUTER_AGENT_SYSTEM_PROMPT,
    OUTER_AGENT_SYSTEM_PROMPT_EN,
    AgentRunRequest,
    GroundedSearchResult,
    GroundedWebSearcher,
    build_game_wiki_files,
    get_outer_agent_system_prompt,
)
from app.api import (
    DEFAULT_TTS_PREVIEW_TEXT,
    DEFAULT_TTS_PREVIEW_TEXT_BY_LANGUAGE,
    SessionController,
    SettingsUpdateRequest,
    TTSPreviewRequest,
)
from app.capture.base import CapturedFrame
from app.config import DEFAULT_APP_LANGUAGE, Settings
from app.engines.base import (
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
    Turn,
)
from app.session import (
    ADVICE_SYSTEM_PROMPT,
    ADVICE_SYSTEM_PROMPT_EN,
    COMPANION_SYSTEM_PROMPT,
    COMPANION_SYSTEM_PROMPT_EN,
    MATCH_BOOTSTRAP_SYSTEM_PROMPT,
    MATCH_BOOTSTRAP_SYSTEM_PROMPT_EN,
    STATE_UPDATER_SYSTEM_PROMPT,
    STATE_UPDATER_SYSTEM_PROMPT_EN,
    TACTICAL_ADVICE_SYSTEM_PROMPT,
    TACTICAL_ADVICE_SYSTEM_PROMPT_EN,
    USER_ASK_SYSTEM_PROMPT,
    USER_ASK_SYSTEM_PROMPT_EN,
    ModelRoute,
    SessionConfig,
    WatchSession,
    build_reply_request,
    build_state_update_request,
    build_user_ask_request,
    run_match_bootstrap,
)
from app.settings_store import UserSettingsStore
from app.state import (
    DEFAULT_STATE_TEMPLATE_MARKDOWN,
    DEFAULT_STATE_TEMPLATE_MARKDOWN_EN,
    MatchState,
    default_state_template_markdown,
    load_game_profile,
)
from app.tts import (
    AudioSpec,
    PcmAudioStream,
    SentenceChunker,
    TTSConfig,
)


class _RecordingEngine:
    """Minimal fake Engine + StructuredJsonCapable recording requests."""

    def __init__(self, json_response: str = "{}") -> None:
        self.requests: list[EngineRequest] = []
        self._json_response = json_response

    async def stream(self, request: EngineRequest) -> AsyncIterator[TextDelta | ReplyDone]:
        self.requests.append(request)
        yield TextDelta(text="ok")
        yield ReplyDone(
            result=ReplyResult(
                text="ok",
                model="fake-model",
                ttft_s=0.05,
                total_s=0.1,
                input_tokens=10,
                output_tokens=2,
                reasoning_tokens=0,
            )
        )

    async def generate_json(
        self,
        request: EngineRequest,
        *,
        response_json_schema: dict | None = None,
    ) -> ReplyResult:
        self.requests.append(request)
        return ReplyResult(
            text=self._json_response,
            model="fake-json-model",
            ttft_s=0.05,
            total_s=0.1,
            input_tokens=10,
            output_tokens=20,
            reasoning_tokens=0,
        )

    async def aclose(self) -> None:
        return None


class _FakeCaptureSource:
    def __init__(self) -> None:
        self._frame = CapturedFrame(
            image_bgr=np.zeros((120, 160, 3), dtype=np.uint8),
            width=160,
            height=120,
            captured_at=1.0,
            wgc_timespan=0,
            sequence=1,
        )

    @property
    def is_running(self) -> bool:
        return True

    @property
    def window_closed(self) -> bool:
        return False

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    def latest_frame(self) -> CapturedFrame | None:
        return self._frame

    async def recent_frames(self, seconds: float) -> list:
        return []

    async def recent_mp4(self, seconds: float) -> object:
        raise NotImplementedError


class _RecordingTTSProvider:
    def __init__(self) -> None:
        self.synthesized_texts: list[str] = []

    async def synthesize_stream(
        self, text: str, config: TTSConfig
    ) -> PcmAudioStream:
        self.synthesized_texts.append(text)

        async def _chunks() -> AsyncIterator[bytes]:
            yield b"\x00\x00" * 64

        return PcmAudioStream(
            audio_spec=AudioSpec(24000, 1, 2),
            chunks=_chunks(),
        )

    async def aclose(self) -> None:
        return None


class _NoopAudioPlayer:
    device_name = "Test Speakers"

    def start(self, audio_spec: AudioSpec) -> None:
        return None

    def enqueue(self, pcm_bytes: bytes, *, generation_id: int) -> bool:
        return True

    def clear(self, *, new_generation_id: int) -> None:
        return None

    def is_playing(self) -> bool:
        return False

    def buffered_seconds(self) -> float:
        return 0.0

    def close(self) -> None:
        return None


class TestBilingualSettingsAndDefaults(unittest.TestCase):
    def test_default_app_language_is_english_and_persists_cleanly(self) -> None:
        self.assertEqual(DEFAULT_APP_LANGUAGE, "en")
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings(_env_file=None)
        self.assertEqual(settings.app_language, "en")

        with tempfile.TemporaryDirectory() as temporary_directory:
            settings_file = Path(temporary_directory) / "settings.json"
            store = UserSettingsStore(
                settings_path=settings_file,
                base_settings_factory=lambda: Settings(_env_file=None),
            )
            public_view = store.build_public_view()
            self.assertEqual(public_view["values"]["app_language"], "en")
            self.assertEqual(
                [item["id"] for item in public_view["presets"]["languages"]],
                ["en", "zh-CN"],
            )

            switched = store.update({"app_language": "zh-CN"})
            self.assertEqual(switched.app_language, "zh-CN")
            self.assertEqual(store.load_effective_settings().app_language, "zh-CN")

            with self.assertRaises(ValueError):
                store.update({"app_language": "fr"})
            self.assertEqual(store.load_effective_settings().app_language, "zh-CN")

            restored = store.update({}, reset_fields=["app_language"])
            self.assertEqual(restored.app_language, "en")


class TestBilingualPromptsAndTemplates(unittest.IsolatedAsyncioTestCase):
    def test_reply_ask_and_state_prompts_follow_language(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            games_dir = Path(temporary_directory)
            profile_en = load_game_profile(
                "Dota 2", games_directory=games_dir, default_language="en"
            )
            profile_zh = load_game_profile(
                "Dota 2", games_directory=games_dir, default_language="zh-CN"
            )
            self.assertEqual(
                profile_en.state_template_markdown,
                DEFAULT_STATE_TEMPLATE_MARKDOWN_EN,
            )
            self.assertEqual(
                profile_zh.state_template_markdown,
                DEFAULT_STATE_TEMPLATE_MARKDOWN,
            )
            self.assertEqual(
                default_state_template_markdown("en"),
                DEFAULT_STATE_TEMPLATE_MARKDOWN_EN,
            )

            match_state = MatchState(game_slug="dota-2")
            route_expectations = (
                (
                    ModelRoute.FAST_COMPANION,
                    COMPANION_SYSTEM_PROMPT_EN,
                    COMPANION_SYSTEM_PROMPT,
                ),
                (
                    ModelRoute.TACTICAL_ADVICE,
                    TACTICAL_ADVICE_SYSTEM_PROMPT_EN,
                    TACTICAL_ADVICE_SYSTEM_PROMPT,
                ),
                (
                    ModelRoute.STRONG_ADVICE,
                    ADVICE_SYSTEM_PROMPT_EN,
                    ADVICE_SYSTEM_PROMPT,
                ),
            )
            for route, expected_en, expected_zh in route_expectations:
                req_en = build_reply_request(
                    route=route,
                    profile=profile_en,
                    match_state=match_state,
                    recent_turns=(),
                    jpeg_bytes=b"jpg",
                    language="en",
                )
                req_zh = build_reply_request(
                    route=route,
                    profile=profile_zh,
                    match_state=match_state,
                    recent_turns=(),
                    jpeg_bytes=b"jpg",
                    language="zh-CN",
                )
                self.assertIn(expected_en, req_en.instructions)
                self.assertIn(expected_zh, req_zh.instructions)

            ask_en = build_user_ask_request(
                question_text="Should I save for BKB?",
                tier="medium",
                profile=profile_en,
                match_state=match_state,
                recent_turns=(Turn(role="assistant", text="Nice kill!"),),
                jpeg_bytes=b"jpg",
                language="en",
            )
            ask_zh = build_user_ask_request(
                question_text="现在要留钱出BKB吗？",
                tier="medium",
                profile=profile_zh,
                match_state=match_state,
                recent_turns=(),
                jpeg_bytes=b"jpg",
                language="zh-CN",
            )
            self.assertIn(USER_ASK_SYSTEM_PROMPT_EN, ask_en.instructions)
            self.assertIn("## Live Player Question", ask_en.text)
            self.assertIn(USER_ASK_SYSTEM_PROMPT, ask_zh.instructions)
            self.assertIn("## 玩家实时提问", ask_zh.text)

            state_en = build_state_update_request(
                profile=profile_en,
                match_state=match_state,
                jpeg_bytes=b"jpg",
                language="en",
            )
            state_zh = build_state_update_request(
                profile=profile_zh,
                match_state=match_state,
                jpeg_bytes=b"jpg",
                language="zh-CN",
            )
            self.assertIn(STATE_UPDATER_SYSTEM_PROMPT_EN, state_en.instructions)
            self.assertIn("## Suggested Notes Template", state_en.text)
            self.assertIn(STATE_UPDATER_SYSTEM_PROMPT, state_zh.instructions)

    async def test_bootstrap_and_wiki_and_agent_prompts_honor_language(self) -> None:
        self.assertEqual(
            get_outer_agent_system_prompt("en"),
            OUTER_AGENT_SYSTEM_PROMPT_EN,
        )
        self.assertEqual(
            get_outer_agent_system_prompt("zh-CN"),
            OUTER_AGENT_SYSTEM_PROMPT,
        )
        self.assertEqual(
            AgentRunRequest(instructions="hi", user_text="yo").reply_language,
            "en",
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            games_dir = Path(temporary_directory)
            profile = load_game_profile(
                "Dota 2", games_directory=games_dir, default_language="en"
            )
            match_state = MatchState(game_slug="dota-2")

            bootstrap_payload = json.dumps(
                {
                    "match_phase": "in_game",
                    "is_final_in_game_roster": True,
                    "anchored_fields": [
                        {
                            "field_name": "player_identity",
                            "label": "Player Hero",
                            "value": "Spectre (Radiant, green bar)",
                            "confidence": 0.95,
                        }
                    ],
                }
            )
            engine_en = _RecordingEngine(json_response=bootstrap_payload)
            await run_match_bootstrap(
                profile=profile,
                match_state=match_state,
                jpeg_bytes=b"jpg",
                model_engine=engine_en,
                language="en",
            )
            self.assertEqual(
                engine_en.requests[0].instructions,
                MATCH_BOOTSTRAP_SYSTEM_PROMPT_EN,
            )

            engine_zh = _RecordingEngine(json_response=bootstrap_payload)
            await run_match_bootstrap(
                profile=profile,
                match_state=match_state,
                jpeg_bytes=b"jpg",
                model_engine=engine_zh,
                language="zh-CN",
            )
            self.assertEqual(
                engine_zh.requests[0].instructions,
                MATCH_BOOTSTRAP_SYSTEM_PROMPT,
            )

            wiki_engine = _RecordingEngine(
                json_response=json.dumps(
                    {
                        "pacing": "fast",
                        "wiki_markdown": "# Dota 2\nCore guide.",
                        "state_template_markdown": "",
                    }
                )
            )
            seen_queries: list[str] = []

            async def _fake_search(query: str) -> GroundedSearchResult:
                seen_queries.append(query)
                return GroundedSearchResult(
                    query=query,
                    summary_markdown="Patch 7.38 highlights.",
                    sources=(("Dota Wiki", "https://example.com/dota"),),
                )

            searcher = GroundedWebSearcher(
                Settings(_env_file=None),
                search_handler=_fake_search,
            )
            await build_game_wiki_files(
                game_name="Dota 2",
                searcher=searcher,
                model_engine=wiki_engine,
                games_directory=games_dir,
                language="en",
            )
            self.assertIn("core gameplay", seen_queries[0])
            self.assertIn("English", wiki_engine.requests[0].instructions)
            saved_template = (games_dir / "dota-2" / "state_template.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("Phase & Role", saved_template)


class TestHotLanguageSwitchAndTTSPreview(unittest.IsolatedAsyncioTestCase):
    async def test_session_hot_language_switch_and_default_tts_preview(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp_root = Path(temporary_directory)
            settings_file = temp_root / "settings.json"
            games_dir = temp_root / "games"

            store = UserSettingsStore(
                settings_path=settings_file,
                base_settings_factory=lambda: Settings(_env_file=None),
            )
            tts_provider = _RecordingTTSProvider()
            controller = SessionController(
                settings_store=store,
                games_directory=games_dir,
                speech_provider_factory=lambda _settings: tts_provider,
                audio_player_factory=lambda **_kwargs: _NoopAudioPlayer(),
            )

            try:
                # WatchSession defaults to English and supports zero-restart hot switching.
                session = WatchSession(
                    _FakeCaptureSource(),
                    _RecordingEngine(),
                    SessionConfig(game_name="Dota 2", games_directory=games_dir),
                )
                self.assertEqual(session.reply_language, "en")
                self.assertEqual(
                    session.profile.state_template_markdown,
                    DEFAULT_STATE_TEMPLATE_MARKDOWN_EN,
                )
                session.set_reply_language("zh-CN")
                self.assertEqual(session.reply_language, "zh-CN")
                self.assertEqual(
                    session.profile.state_template_markdown,
                    DEFAULT_STATE_TEMPLATE_MARKDOWN,
                )

                # Default preview text follows active app_language ("en" first).
                await controller.preview_tts(TTSPreviewRequest())
                self.assertEqual(
                    tts_provider.synthesized_texts[-1],
                    DEFAULT_TTS_PREVIEW_TEXT_BY_LANGUAGE["en"],
                )

                # Switch app_language via update_settings -> preview picks Chinese automatically.
                update_response = await controller.update_settings(
                    SettingsUpdateRequest(app_language="zh-CN")
                )
                self.assertTrue(update_response["hot_reload"]["language_applied_live"])
                self.assertEqual(
                    update_response["settings"]["values"]["app_language"],
                    "zh-CN",
                )

                await controller.preview_tts(TTSPreviewRequest())
                self.assertEqual(
                    tts_provider.synthesized_texts[-1],
                    DEFAULT_TTS_PREVIEW_TEXT,
                )

                # Explicit text override still wins over language default.
                await controller.preview_tts(
                    TTSPreviewRequest(text="Custom test phrase.")
                )
                self.assertEqual(
                    tts_provider.synthesized_texts[-1],
                    "Custom test phrase.",
                )
            finally:
                await controller.shutdown()


class TestEnglishSentenceChunker(unittest.TestCase):
    def test_english_short_comma_clauses_are_not_chopped_prematurely(self) -> None:
        chunker = SentenceChunker()
        self.assertEqual(chunker.push_delta("Hey there, "), [])
        self.assertEqual(chunker.push_delta("that was a super clean double kill!"), [
            "Hey there, that was a super clean double kill!"
        ])

        tactical_chunker = SentenceChunker()
        sentence = "Looks like mid wave is free, you might have a nice timing to grab your item."
        emitted: list[str] = []
        for character in sentence:
            emitted.extend(tactical_chunker.push_delta(character))
        emitted.extend(tactical_chunker.flush())
        self.assertEqual(emitted, [sentence])

    def test_long_english_clause_splits_cleanly_at_comma_without_mid_word_cut(
        self,
    ) -> None:
        chunker = SentenceChunker()
        text = (
            "By the way, you already have enough gold for your next core item, "
            "so whenever this wave clears it looks super safe to pick it up."
        )
        emitted = chunker.push_delta(text) + chunker.flush()
        self.assertEqual(
            emitted,
            [
                "By the way, you already have enough gold for your next core item",
                "so whenever this wave clears it looks super safe to pick it up.",
            ],
        )

    def test_long_english_run_on_splits_on_word_boundaries(self) -> None:
        chunker = SentenceChunker()
        run_on = (
            "you really pulled off an unbelievable turnaround in the river fight "
            "and somehow walked out with ten health while their whole team chased "
            "you all the way back to the tower"
        )
        emitted = chunker.push_delta(run_on) + chunker.flush()
        self.assertGreaterEqual(len(emitted), 2)
        self.assertEqual(" ".join(emitted), run_on)

    def test_invalid_non_cjk_char_weight_raises_value_error(self) -> None:
        for invalid_weight in (0.0, -0.5, 1.5, float("nan"), True):
            with self.subTest(invalid_weight=invalid_weight):
                with self.assertRaises(ValueError):
                    SentenceChunker(non_cjk_char_weight=invalid_weight)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
