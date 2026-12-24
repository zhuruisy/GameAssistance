"""Offline unit tests for TTS config fields, base contracts, and SentenceChunker."""

from __future__ import annotations

import math
import os
import unittest
from collections.abc import AsyncIterator
from dataclasses import FrozenInstanceError
from unittest.mock import patch

from pydantic import ValidationError

from app.config import Settings
from app.tts import (
    DEFAULT_CHANNELS,
    DEFAULT_FIRST_CLAUSE_MIN_CHARS,
    DEFAULT_HARD_SPLIT_CHARS,
    DEFAULT_SAMPLE_RATE_HZ,
    DEFAULT_SAMPLE_WIDTH_BYTES,
    DEFAULT_SOFT_SPLIT_CHARS,
    DEFAULT_TTS_MODEL,
    DEFAULT_TTS_VOICE,
    AudioPlayer,
    AudioSpec,
    PcmAudioStream,
    SentenceChunker,
    SpeechProvider,
    TTSConfig,
    TTSError,
    TTSStats,
    sanitize_text_for_speech,
)


class TestSettingsTTSFields(unittest.TestCase):
    def test_defaults_without_reading_dotenv_file(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings(_env_file=None)

        self.assertIsNone(settings.openrouter_api_key)
        self.assertEqual(settings.tts_model, DEFAULT_TTS_MODEL)
        self.assertEqual(settings.tts_voice, DEFAULT_TTS_VOICE)
        self.assertEqual(settings.tts_format, "pcm")
        self.assertAlmostEqual(settings.tts_speed, 1.12)
        self.assertIsNone(settings.tts_instructions)

    def test_environment_overrides(self) -> None:
        env_overrides = {
            "TTS_MODEL": "microsoft/mai-voice-2.1-flash",
            "TTS_VOICE": "zh_female_test_voice",
            "TTS_FORMAT": "mp3",
            "TTS_SPEED": "1.25",
            "TTS_INSTRUCTIONS": "语气温柔、轻松自然",
        }
        with patch.dict(os.environ, env_overrides, clear=True):
            settings = Settings(_env_file=None)

        self.assertEqual(settings.tts_model, "microsoft/mai-voice-2.1-flash")
        self.assertEqual(settings.tts_voice, "zh_female_test_voice")
        self.assertEqual(settings.tts_format, "mp3")
        self.assertAlmostEqual(settings.tts_speed, 1.25)
        self.assertEqual(settings.tts_instructions, "语气温柔、轻松自然")

    def test_empty_env_values_fall_back_to_defaults(self) -> None:
        empty_env = {
            "TTS_MODEL": "",
            "TTS_VOICE": "",
            "TTS_FORMAT": "",
            "TTS_SPEED": "",
            "TTS_INSTRUCTIONS": "",
        }
        with patch.dict(os.environ, empty_env, clear=True):
            settings = Settings(_env_file=None)

        self.assertEqual(settings.tts_model, DEFAULT_TTS_MODEL)
        self.assertEqual(settings.tts_voice, DEFAULT_TTS_VOICE)
        self.assertEqual(settings.tts_format, "pcm")
        self.assertAlmostEqual(settings.tts_speed, 1.12)
        self.assertIsNone(settings.tts_instructions)

    def test_invalid_tts_format_or_speed_raises_validation_error(self) -> None:
        with patch.dict(os.environ, {"TTS_FORMAT": "wav"}, clear=True):
            with self.assertRaises(ValidationError):
                Settings(_env_file=None)

        for invalid_speed in ("0.1", "4.5", "nan", "inf"):
            with self.subTest(invalid_speed=invalid_speed):
                with patch.dict(os.environ, {"TTS_SPEED": invalid_speed}, clear=True):
                    with self.assertRaises(ValidationError):
                        Settings(_env_file=None)


class TestTTSBaseContracts(unittest.TestCase):
    def test_audio_spec_defaults_and_properties(self) -> None:
        audio_spec = AudioSpec()
        self.assertEqual(audio_spec.sample_rate_hz, DEFAULT_SAMPLE_RATE_HZ)
        self.assertEqual(audio_spec.channels, DEFAULT_CHANNELS)
        self.assertEqual(audio_spec.sample_width_bytes, DEFAULT_SAMPLE_WIDTH_BYTES)
        self.assertEqual(audio_spec.frame_bytes, 2)
        self.assertEqual(audio_spec.bytes_per_second, 48000)

        stereo_spec = AudioSpec(sample_rate_hz=48000, channels=2, sample_width_bytes=2)
        self.assertEqual(stereo_spec.frame_bytes, 4)
        self.assertEqual(stereo_spec.bytes_per_second, 192000)

        with self.assertRaises(FrozenInstanceError):
            audio_spec.channels = 2  # type: ignore[misc]

    def test_audio_spec_rejects_invalid_bounds(self) -> None:
        invalid_kwargs = [
            {"sample_rate_hz": 0},
            {"sample_rate_hz": -24000},
            {"sample_rate_hz": True},
            {"channels": 0},
            {"channels": -1},
            {"sample_width_bytes": 0},
            {"sample_width_bytes": False},
        ]
        for kwargs in invalid_kwargs:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    AudioSpec(**kwargs)  # type: ignore[arg-type]

    def test_tts_config_defaults_and_normalization(self) -> None:
        config = TTSConfig()
        self.assertEqual(config.model, DEFAULT_TTS_MODEL)
        self.assertEqual(config.voice, DEFAULT_TTS_VOICE)
        self.assertEqual(config.response_format, "pcm")
        self.assertAlmostEqual(config.speed, 1.12)
        self.assertIsNone(config.instructions)
        self.assertEqual(config.fallback_audio_spec, AudioSpec(24000, 1, 2))
        self.assertTrue(config.interrupt_on_new_reply)

        blank_instructions_config = TTSConfig(instructions="   ")
        self.assertIsNone(blank_instructions_config.instructions)

        trimmed_instructions_config = TTSConfig(instructions="  开心一点  ")
        self.assertEqual(trimmed_instructions_config.instructions, "开心一点")

    def test_tts_config_rejects_invalid_values(self) -> None:
        invalid_kwargs = [
            {"model": ""},
            {"model": "   "},
            {"voice": ""},
            {"response_format": "ogg"},
            {"speed": 0.24},
            {"speed": 4.01},
            {"speed": math.nan},
            {"speed": math.inf},
            {"speed": True},
            {"sample_rate_hz": 0},
            {"channels": 0},
            {"connect_timeout_seconds": 0.0},
            {"connect_timeout_seconds": -5.0},
            {"connect_timeout_seconds": math.inf},
            {"read_timeout_seconds": 0.0},
            {"read_timeout_seconds": math.nan},
            {"sentence_queue_maxsize": 0},
            {"sentence_queue_maxsize": False},
            {"max_buffered_seconds": -1.0},
            {"interrupt_on_new_reply": 1},
        ]
        for kwargs in invalid_kwargs:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    TTSConfig(**kwargs)  # type: ignore[arg-type]

    def test_tts_stats_and_error_and_protocols(self) -> None:
        stats = TTSStats()
        self.assertEqual(stats.sentences_enqueued, 0)
        self.assertIsNone(stats.last_ttfa_seconds)
        self.assertFalse(stats.is_speaking)
        self.assertFalse(stats.is_muted)

        with self.assertRaises(ValueError):
            TTSStats(sentences_enqueued=-1)
        with self.assertRaises(ValueError):
            TTSStats(last_ttfa_seconds=-0.1)
        with self.assertRaises(ValueError):
            TTSStats(last_ttfa_seconds=math.nan)

        error = TTSError("network timeout")
        self.assertIsInstance(error, Exception)

        class DummyProvider:
            async def synthesize_stream(
                self, text: str, config: TTSConfig
            ) -> PcmAudioStream:
                async def _empty_chunks() -> AsyncIterator[bytes]:
                    if False:
                        yield b""

                return PcmAudioStream(
                    audio_spec=config.fallback_audio_spec,
                    chunks=_empty_chunks(),
                )

            async def aclose(self) -> None:
                return None

        class DummyPlayer:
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

        self.assertIsInstance(DummyProvider(), SpeechProvider)
        self.assertIsInstance(DummyPlayer(), AudioPlayer)


class TestSanitizeTextForSpeech(unittest.TestCase):
    def test_strips_markdown_and_collapses_whitespace(self) -> None:
        self.assertEqual(
            sanitize_text_for_speech("**直接拿下** `蓝鸟`！"),
            "直接拿下 蓝鸟！",
        )
        self.assertEqual(
            sanitize_text_for_speech("### 建议\n- 先别急着重掷\n>   留点金币  "),
            "建议 先别急着重掷 留点金币",
        )
        self.assertEqual(
            sanitize_text_for_speech("__稳赢__ ~~不亏~~ [攻略](https://example.com)"),
            "稳赢 不亏 攻略",
        )

    def test_skips_empty_whitespace_and_punctuation_only(self) -> None:
        for silent_input in ("", "   ", "\n\t  ", "...", "……", "！！！", "**...**", "---"):
            with self.subTest(silent_input=silent_input):
                self.assertEqual(sanitize_text_for_speech(silent_input), "")

    def test_keeps_numbers_and_decimals(self) -> None:
        self.assertEqual(sanitize_text_for_speech("5.0 秒"), "5.0 秒")
        self.assertEqual(sanitize_text_for_speech("x2.5"), "x2.5")
        self.assertEqual(sanitize_text_for_speech("血量 20/20，战绩 3/1/5"), "血量 20/20，战绩 3/1/5")

    def test_strips_single_asterisks_tables_paths_underscores_and_trailing_weak_punctuation(
        self,
    ) -> None:
        self.assertEqual(
            sanitize_text_for_speech("*这波很稳*，注意 *买活*，"),
            "这波很稳，注意 买活",
        )
        self.assertEqual(
            sanitize_text_for_speech(
                "| 英雄 | 定位 |\n| --- | --- |\n| 幽鬼 | 后期核心 |"
            ),
            "英雄 定位 幽鬼 后期核心",
        )
        self.assertEqual(
            sanitize_text_for_speech(
                "已更新 `games/dota-2/wiki.md` 和 `hud_regions.json`；"
            ),
            "已更新 games dota-2 wiki 和 hud regions",
        )
        self.assertEqual(
            sanitize_text_for_speech("可以走 fast/medium 路线、"),
            "可以走 fast medium 路线",
        )
        # Strong terminators remain intact while dangling trailing commas/semicolons are trimmed.
        self.assertEqual(
            sanitize_text_for_speech("队友还在复活，"),
            "队友还在复活",
        )
        self.assertEqual(
            sanitize_text_for_speech("哇，这波太稳了！"),
            "哇，这波太稳了！",
        )


class TestSentenceChunker(unittest.TestCase):
    def test_validates_thresholds(self) -> None:
        chunker = SentenceChunker()
        self.assertEqual(chunker.first_clause_min_chars, DEFAULT_FIRST_CLAUSE_MIN_CHARS)
        self.assertEqual(chunker.soft_split_chars, DEFAULT_SOFT_SPLIT_CHARS)
        self.assertEqual(chunker.hard_split_chars, DEFAULT_HARD_SPLIT_CHARS)

        with self.assertRaises(ValueError):
            SentenceChunker(first_clause_min_chars=0)
        with self.assertRaises(ValueError):
            SentenceChunker(first_clause_min_chars=15, soft_split_chars=10)
        with self.assertRaises(ValueError):
            SentenceChunker(soft_split_chars=30, hard_split_chars=25)
        with self.assertRaises(ValueError):
            SentenceChunker(first_clause_min_chars=True)  # type: ignore[arg-type]

    def test_strong_terminators_emit_immediately_in_multi_char_and_char_by_char(
        self,
    ) -> None:
        text = "哇，这波操作太秀了！直接拿下蓝鸟很稳。还要重掷吗？"
        expected = [
            "哇，这波操作太秀了！",
            "直接拿下蓝鸟很稳。",
            "还要重掷吗？",
        ]

        multi_chunker = SentenceChunker()
        emitted_multi = multi_chunker.push_delta(text) + multi_chunker.flush()
        self.assertEqual(emitted_multi, expected)

        char_chunker = SentenceChunker()
        emitted_char: list[str] = []
        for character in text:
            emitted_char.extend(char_chunker.push_delta(character))
        emitted_char.extend(char_chunker.flush())
        self.assertEqual(emitted_char, expected)

    def test_closing_quotes_and_brackets_stay_attached_to_sentence(self) -> None:
        cases = [
            ('他说：“太秀了！”然后直接赢了。', ["他说：“太秀了！”", "然后直接赢了。"]),
            ('系统提示「买下蓝鸟！」下回合稳了。', ["系统提示「买下蓝鸟！」", "下回合稳了。"]),
            ('（先别重掷！）金币留着买大树。', ["（先别重掷！）", "金币留着买大树。"]),
            ('"太秀了！"下一波继续。', ['"太秀了！"', "下一波继续。"]),
        ]
        for text, expected in cases:
            with self.subTest(mode="multi", text=text):
                chunker = SentenceChunker()
                result = chunker.push_delta(text) + chunker.flush()
                self.assertEqual(result, expected)

            with self.subTest(mode="char_by_char", text=text):
                chunker = SentenceChunker()
                result = []
                for character in text:
                    result.extend(chunker.push_delta(character))
                result.extend(chunker.flush())
                self.assertEqual(result, expected)

    def test_multi_char_strong_punctuation_inside_quotes_streamed_char_by_char(
        self,
    ) -> None:
        chunker = SentenceChunker()
        emitted: list[str] = []
        for character in '他说：“真的假的！？”快点上！':
            emitted.extend(chunker.push_delta(character))
        emitted.extend(chunker.flush())
        self.assertEqual(emitted, ["他说：“真的假的！？”", "快点上！"])

    def test_english_contraction_does_not_delay_strong_terminator(self) -> None:
        chunker = SentenceChunker()
        emitted = chunker.push_delta("Let's go!")
        self.assertEqual(emitted, ["Let's go!"])
        self.assertEqual(chunker.pending_text, "")

    def test_early_comma_split_on_first_clause_but_not_short_mid_reply_commas(
        self,
    ) -> None:
        self.assertEqual(DEFAULT_FIRST_CLAUSE_MIN_CHARS, 24)
        chunker = SentenceChunker(
            first_clause_min_chars=10,
            soft_split_chars=28,
            hard_split_chars=60,
        )
        # First clause reaches >= 10 chars at the first comma -> splits early and trims dangling comma.
        first_emitted = chunker.push_delta("你现在金币刚好够买蓝鸟，")
        self.assertEqual(first_emitted, ["你现在金币刚好够买蓝鸟"])
        self.assertTrue(chunker.has_emitted_sentence)

        # Short mid-reply comma (< 28 chars) stays buffered for natural prosody.
        second_emitted = chunker.push_delta("赶紧拿下别犹豫，")
        self.assertEqual(second_emitted, [])
        self.assertEqual(chunker.pending_text, "赶紧拿下别犹豫，")

        # Strong terminator flushes the combined second sentence cleanly.
        third_emitted = chunker.push_delta("不然下回合就没了。")
        self.assertEqual(third_emitted, ["赶紧拿下别犹豫，不然下回合就没了。"])

    def test_default_24_char_first_clause_keeps_short_companion_reply_intact(
        self,
    ) -> None:
        chunker = SentenceChunker()
        self.assertEqual(chunker.push_delta("队友还在读秒复活，"), [])
        self.assertFalse(chunker.has_emitted_sentence)
        self.assertEqual(
            chunker.push_delta("这波先稳住节奏就行。"),
            ["队友还在读秒复活，这波先稳住节奏就行。"],
        )

    def test_short_opening_comma_does_not_split_prematurely(self) -> None:
        chunker = SentenceChunker(first_clause_min_chars=10)
        self.assertEqual(chunker.push_delta("哇，"), [])
        self.assertFalse(chunker.has_emitted_sentence)
        self.assertEqual(chunker.push_delta("这波稳了！"), ["哇，这波稳了！"])

    def test_long_mid_reply_clause_splits_at_weak_terminator_once_soft_limit_reached(
        self,
    ) -> None:
        chunker = SentenceChunker(
            first_clause_min_chars=10,
            soft_split_chars=20,
            hard_split_chars=60,
        )
        self.assertEqual(chunker.push_delta("先买蓝鸟！"), ["先买蓝鸟！"])

        long_clause = "这件摇钱树虽然现在看着贵一点但是后面收益非常高"
        emitted = chunker.push_delta(long_clause + "，可以留着。")
        self.assertEqual(emitted, [long_clause, "可以留着。"])

    def test_decimal_version_ellipsis_and_abbreviation_period_protection(self) -> None:
        # Whole delta and char-by-char must keep decimals/versions/abbreviations intact.
        protected_sentences = [
            "摇钱树冷却 5.0 秒，治疗量 x2.5 倍，版本是 v3.0 很强。",
            "对面护甲 12.5 点，血量 1,000 点，别慌。",
            "Dr. Mundo vs. Boss e.g. top lane is fine. 下波团战稳了。",
            "等等...好像还能反打！",
        ]
        expected_outputs = [
            ["摇钱树冷却 5.0 秒，治疗量 x2.5 倍，版本是 v3.0 很强。"],
            ["对面护甲 12.5 点，血量 1,000 点，别慌。"],
            ["Dr. Mundo vs. Boss e.g. top lane is fine.", "下波团战稳了。"],
            ["等等...好像还能反打！"],
        ]

        for text, expected in zip(protected_sentences, expected_outputs, strict=True):
            with self.subTest(mode="multi", text=text):
                chunker = SentenceChunker()
                result = chunker.push_delta(text) + chunker.flush()
                self.assertEqual(result, expected)

            with self.subTest(mode="char_by_char", text=text):
                chunker = SentenceChunker()
                result = []
                for character in text:
                    result.extend(chunker.push_delta(character))
                result.extend(chunker.flush())
                self.assertEqual(result, expected)

    def test_decimal_split_right_at_period_delta_boundary(self) -> None:
        chunker = SentenceChunker()
        self.assertEqual(chunker.push_delta("冷却 5."), [])
        self.assertEqual(chunker.push_delta("0 秒。"), ["冷却 5.0 秒。"])

    def test_english_period_splits_on_space_or_cjk_or_flush(self) -> None:
        chunker = SentenceChunker()
        self.assertEqual(chunker.push_delta("Nice play."), [])
        self.assertEqual(chunker.push_delta(" Next turn!"), ["Nice play.", "Next turn!"])

        cjk_chunker = SentenceChunker()
        self.assertEqual(
            cjk_chunker.push_delta("Good job.直接拿下！"),
            ["Good job.", "直接拿下！"],
        )

        flush_chunker = SentenceChunker()
        self.assertEqual(flush_chunker.push_delta("Nice play."), [])
        self.assertEqual(flush_chunker.flush(), ["Nice play."])

    def test_hard_split_breaks_long_run_on_without_punctuation(self) -> None:
        chunker = SentenceChunker(
            first_clause_min_chars=10,
            soft_split_chars=20,
            hard_split_chars=30,
        )
        run_on = "现在场上局势非常有利我们直接买下商店里的蓝鸟然后把摇钱树放到中间触发联动效果肯定能稳稳拿下这一局"
        emitted = chunker.push_delta(run_on)
        emitted.extend(chunker.flush())

        self.assertGreaterEqual(len(emitted), 2)
        for segment in emitted:
            self.assertLessEqual(len(segment), 30)
        self.assertEqual("".join(emitted), run_on)

    def test_hard_split_prefers_whitespace_for_english_run_on(self) -> None:
        chunker = SentenceChunker(
            first_clause_min_chars=10,
            soft_split_chars=15,
            hard_split_chars=25,
        )
        run_on = "buy the blue bird right now and keep gold for next round"
        emitted = chunker.push_delta(run_on) + chunker.flush()
        self.assertGreaterEqual(len(emitted), 2)
        # Ensure English words are not sliced mid-word.
        for segment in emitted:
            self.assertNotIn("bi rd", segment)
        self.assertEqual(" ".join(emitted), run_on)

    def test_flush_and_reset_behavior(self) -> None:
        chunker = SentenceChunker()
        self.assertEqual(chunker.push_delta("这波没有标点结尾"), [])
        self.assertEqual(chunker.pending_text, "这波没有标点结尾")
        self.assertEqual(chunker.flush(), ["这波没有标点结尾"])
        self.assertEqual(chunker.pending_text, "")
        self.assertEqual(chunker.flush(), [])

        chunker.push_delta("半截被打断的话")
        self.assertEqual(chunker.pending_text, "半截被打断的话")
        chunker.reset()
        self.assertEqual(chunker.pending_text, "")
        self.assertFalse(chunker.has_emitted_sentence)
        self.assertEqual(chunker.flush(), [])

    def test_markdown_and_punctuation_only_chunks_are_cleaned_or_skipped(self) -> None:
        chunker = SentenceChunker()
        self.assertEqual(chunker.push_delta("   \n...\n！！！"), [])
        self.assertFalse(chunker.has_emitted_sentence)

        emitted = chunker.push_delta("### 总结\n- **直接买** `蓝鸟`！\n...")
        emitted.extend(chunker.flush())
        self.assertEqual(emitted, ["总结", "直接买 蓝鸟！"])

    def test_stray_post_split_punctuation_streamed_char_by_char_is_dropped(self) -> None:
        chunker = SentenceChunker()
        emitted: list[str] = []
        for character in "太秀了！！快买。":
            emitted.extend(chunker.push_delta(character))
        emitted.extend(chunker.flush())
        self.assertEqual(emitted, ["太秀了！", "快买。"])


if __name__ == "__main__":
    unittest.main()
