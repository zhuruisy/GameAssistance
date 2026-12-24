"""Offline unit tests for ``SpeechConsumer`` dual-coroutine synthesis and interruption."""

from __future__ import annotations

import asyncio
import struct
import tempfile
import unittest
from collections.abc import AsyncIterator
from pathlib import Path

import numpy as np

from app.capture.base import CapturedFrame, ClipResult, EncodedFrame
from app.engines.base import EngineEvent, EngineRequest, ReplyDone, ReplyResult, TextDelta
from app.session import (
    ModelRoute,
    ReplyCancelledEvent,
    ReplyCompletedEvent,
    ReplyStartedEvent,
    ReplyTextDeltaEvent,
    SessionConfig,
    SessionEvent,
    SessionStatus,
    SessionStatusEvent,
    WatchSession,
)
from app.tts.base import AudioSpec, PcmAudioStream, TTSConfig, TTSError
from app.tts.consumer import SpeechConsumer


class _FakeChunkStream:
    """Controllable async PCM stream tracking close and supporting mid-stream gates."""

    def __init__(
        self,
        chunks: list[bytes],
        *,
        gate_after_first: asyncio.Event | None = None,
        on_first_chunk: asyncio.Event | None = None,
        fail_with: Exception | None = None,
    ) -> None:
        self._chunks = list(chunks)
        self._index = 0
        self._gate_after_first = gate_after_first
        self._on_first_chunk = on_first_chunk
        self._fail_with = fail_with
        self.closed = False

    def __aiter__(self) -> _FakeChunkStream:
        return self

    async def __anext__(self) -> bytes:
        if self.closed:
            raise StopAsyncIteration
        if self._index == 1 and self._gate_after_first is not None:
            await self._gate_after_first.wait()
        if self._fail_with is not None and self._index == 1:
            error = self._fail_with
            self._fail_with = None
            raise error
        if self._index >= len(self._chunks):
            await self.aclose()
            raise StopAsyncIteration
        chunk = self._chunks[self._index]
        self._index += 1
        if self._index == 1 and self._on_first_chunk is not None:
            self._on_first_chunk.set()
        return chunk

    async def aclose(self) -> None:
        self.closed = True


class _FakeSpeechProvider:
    """Controllable in-memory ``SpeechProvider`` for deterministic consumer tests."""

    def __init__(self) -> None:
        self.requested_texts: list[str] = []
        self.streams_created: list[_FakeChunkStream] = []
        self.closed = False
        self._gates_by_call: dict[int, asyncio.Event] = {}
        self._first_chunk_events_by_call: dict[int, asyncio.Event] = {}
        self._open_errors_by_call: dict[int, Exception] = {}
        self._stream_errors_by_call: dict[int, Exception] = {}
        self._synthesis_started_events: dict[int, asyncio.Event] = {}

    def arm_gate(self, call_index: int) -> tuple[asyncio.Event, asyncio.Event]:
        """Pause stream ``call_index`` (0-based) after chunk #1 until gate is set."""
        first_chunk = asyncio.Event()
        gate = asyncio.Event()
        self._first_chunk_events_by_call[call_index] = first_chunk
        self._gates_by_call[call_index] = gate
        return first_chunk, gate

    def arm_open_error(self, call_index: int, error: Exception) -> None:
        self._open_errors_by_call[call_index] = error

    def arm_stream_error(self, call_index: int, error: Exception) -> None:
        self._stream_errors_by_call[call_index] = error

    def watch_call_start(self, call_index: int) -> asyncio.Event:
        started = asyncio.Event()
        self._synthesis_started_events[call_index] = started
        return started

    async def synthesize_stream(
        self, text: str, config: TTSConfig
    ) -> PcmAudioStream:
        call_index = len(self.requested_texts)
        self.requested_texts.append(text)
        self.requested_configs = getattr(self, "requested_configs", [])
        self.requested_configs.append(config)
        started_event = self._synthesis_started_events.get(call_index)
        if started_event is not None:
            started_event.set()

        if call_index in self._open_errors_by_call:
            raise self._open_errors_by_call[call_index]

        chunk_a = struct.pack("<2h", 100 + call_index, 200 + call_index)
        chunk_b = struct.pack("<2h", 300 + call_index, 400 + call_index)
        stream = _FakeChunkStream(
            [chunk_a, chunk_b],
            gate_after_first=self._gates_by_call.get(call_index),
            on_first_chunk=self._first_chunk_events_by_call.get(call_index),
            fail_with=self._stream_errors_by_call.get(call_index),
        )
        self.streams_created.append(stream)
        return PcmAudioStream(
            audio_spec=config.fallback_audio_spec,
            chunks=stream,
        )

    async def aclose(self) -> None:
        self.closed = True


class _FakeAudioPlayer:
    """In-memory ``AudioPlayer`` enforcing generation_id fencing and recording events."""

    def __init__(self) -> None:
        self.started_specs: list[AudioSpec] = []
        self.enqueued: list[tuple[int, bytes]] = []
        self.rejected: list[tuple[int, bytes]] = []
        self.clears: list[int] = []
        self.completed_generations: list[int] = []
        self.current_generation_id: int = 0
        self.playing: bool = False
        self.buffered_seconds_value: float = 0.0
        self.closed: bool = False

    def start(self, audio_spec: AudioSpec) -> None:
        self.started_specs.append(audio_spec)

    def enqueue(self, pcm_bytes: bytes, *, generation_id: int) -> bool:
        if generation_id != self.current_generation_id:
            self.rejected.append((generation_id, pcm_bytes))
            return False
        self.enqueued.append((generation_id, pcm_bytes))
        self.playing = True
        return True

    def mark_utterance_complete(self, *, generation_id: int) -> bool:
        if generation_id != self.current_generation_id:
            return False
        self.completed_generations.append(generation_id)
        return True

    def clear(self, *, new_generation_id: int) -> None:
        self.current_generation_id = new_generation_id
        self.clears.append(new_generation_id)
        self.playing = False
        self.buffered_seconds_value = 0.0

    def is_playing(self) -> bool:
        return self.playing

    def buffered_seconds(self) -> float:
        return self.buffered_seconds_value

    def close(self) -> None:
        self.closed = True
        self.playing = False


def _dummy_reply_result(text: str) -> ReplyResult:
    return ReplyResult(
        text=text,
        model="gemini-4-helium",
        ttft_s=0.3,
        total_s=0.6,
        input_tokens=100,
        output_tokens=20,
        reasoning_tokens=0,
    )


async def _push_events_from_queue(
    queue: asyncio.Queue[SessionEvent | None],
) -> AsyncIterator[SessionEvent]:
    while True:
        item = await queue.get()
        if item is None:
            return
        yield item


class TestSpeechConsumer(unittest.IsolatedAsyncioTestCase):
    async def test_1_end_to_end_streaming_synthesizes_sentences_in_order(self) -> None:
        provider = _FakeSpeechProvider()
        player = _FakeAudioPlayer()
        consumer = SpeechConsumer(provider, player, TTSConfig())

        async def _events() -> AsyncIterator[SessionEvent]:
            yield ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 10, 100.0)
            yield ReplyTextDeltaEvent(1, "哇，这波操作太秀了！")
            yield ReplyTextDeltaEvent(1, "先别急着重掷，")
            yield ReplyTextDeltaEvent(1, "直接拿下蓝鸟很稳")
            yield ReplyCompletedEvent(
                1,
                ModelRoute.FAST_COMPANION,
                "fast",
                10,
                _dummy_reply_result("哇，这波操作太秀了！先别急着重掷，直接拿下蓝鸟很稳"),
                101.0,
            )

        await consumer.run(_events())
        stats = consumer.stats()

        self.assertEqual(
            provider.requested_texts,
            ["哇，这波操作太秀了！", "先别急着重掷，直接拿下蓝鸟很稳"],
        )
        self.assertEqual(len(player.enqueued), 4)  # 2 sentences * 2 chunks each
        self.assertEqual(player.completed_generations, [0, 0])
        self.assertEqual(stats.sentences_enqueued, 2)
        self.assertEqual(stats.sentences_synthesized, 2)
        self.assertEqual(stats.sentences_cancelled, 0)
        self.assertEqual(stats.errors_count, 0)
        self.assertEqual(stats.bytes_played, 16)
        self.assertIsNotNone(stats.last_ttfa_seconds)
        self.assertTrue(all(stream.closed for stream in provider.streams_created))

        await consumer.aclose()
        self.assertTrue(player.closed)
        self.assertTrue(provider.closed)

    async def test_2_mid_http_stream_reply_cancelled_cancels_drains_and_rejects_stale(
        self,
    ) -> None:
        provider = _FakeSpeechProvider()
        first_chunk_arrived, _gate = provider.arm_gate(0)
        player = _FakeAudioPlayer()
        consumer = SpeechConsumer(provider, player, TTSConfig())

        event_queue: asyncio.Queue[SessionEvent | None] = asyncio.Queue()
        run_task = asyncio.create_task(
            consumer.run(_push_events_from_queue(event_queue))
        )

        await event_queue.put(
            ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 1, 10.0)
        )
        # Emit two complete sentences: sentence #1 starts streaming & pauses at gate,
        # sentence #2 sits queued behind it in sentence_queue.
        await event_queue.put(ReplyTextDeltaEvent(1, "第一句正在读！第二句在排队！"))
        await asyncio.wait_for(first_chunk_arrived.wait(), timeout=2.0)

        # Cancel reply mid-HTTP-stream!
        await event_queue.put(ReplyCancelledEvent(1, "第一句正在读！", 10.5))
        await event_queue.put(None)
        await asyncio.wait_for(run_task, timeout=2.0)

        # Only sentence #1 was sent to provider; sentence #2 was drained before HTTP!
        self.assertEqual(provider.requested_texts, ["第一句正在读！"])
        self.assertTrue(provider.streams_created[0].closed)
        self.assertEqual(player.clears, [1])
        self.assertEqual(consumer.generation_id, 1)

        # Prove stale generation_id=0 late chunk is silently rejected by player!
        self.assertFalse(player.enqueue(b"\x01\x02", generation_id=0))
        self.assertEqual(len(player.rejected), 1)

        stats = consumer.stats()
        self.assertEqual(stats.interrupts_count, 1)
        self.assertEqual(stats.sentences_synthesized, 0)
        self.assertGreaterEqual(stats.sentences_cancelled, 2)

        await consumer.aclose()

    async def test_3_post_text_interrupt_stops_playing_tail_and_idle_returns_false(
        self,
    ) -> None:
        provider = _FakeSpeechProvider()
        sentence_2_first_chunk, _gate = provider.arm_gate(1)
        player = _FakeAudioPlayer()
        consumer = SpeechConsumer(provider, player, TTSConfig())

        event_queue: asyncio.Queue[SessionEvent | None] = asyncio.Queue()
        run_task = asyncio.create_task(
            consumer.run(_push_events_from_queue(event_queue))
        )

        # LLM finishes printing full text (ReplyCompletedEvent already fired),
        # while TTS is still mid-synthesis on sentence #2!
        await event_queue.put(
            ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 1, 10.0)
        )
        await event_queue.put(ReplyTextDeltaEvent(1, "第一句！第二句慢慢播！"))
        await event_queue.put(
            ReplyCompletedEvent(
                1,
                ModelRoute.FAST_COMPANION,
                "fast",
                1,
                _dummy_reply_result("第一句！第二句慢慢播！"),
                10.2,
            )
        )
        await asyncio.wait_for(sentence_2_first_chunk.wait(), timeout=2.0)

        # User presses ']' AFTER text completed printing -> interrupts TTS immediately!
        interrupted = await consumer.interrupt(reason="user_cancel")
        self.assertTrue(interrupted)
        self.assertEqual(player.clears, [1])
        self.assertFalse(player.is_playing())

        # Pressing ']' again while completely idle returns False cleanly.
        self.assertFalse(await consumer.interrupt(reason="user_cancel"))

        await event_queue.put(None)
        await asyncio.wait_for(run_task, timeout=2.0)
        await consumer.aclose()

    async def test_4_interrupt_on_new_reply_preempts_previous_reply_audio(self) -> None:
        provider = _FakeSpeechProvider()
        reply_1_first_chunk, _gate = provider.arm_gate(0)
        reply_2_started = provider.watch_call_start(1)
        player = _FakeAudioPlayer()
        consumer = SpeechConsumer(
            provider,
            player,
            TTSConfig(interrupt_on_new_reply=True),
        )

        event_queue: asyncio.Queue[SessionEvent | None] = asyncio.Queue()
        run_task = asyncio.create_task(
            consumer.run(_push_events_from_queue(event_queue))
        )

        await event_queue.put(
            ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 1, 10.0)
        )
        await event_queue.put(ReplyTextDeltaEvent(1, "第一条旧回复还在播！"))
        await asyncio.wait_for(reply_1_first_chunk.wait(), timeout=2.0)

        # Reply #2 starts while reply #1 is still streaming -> preempts reply #1!
        await event_queue.put(
            ReplyStartedEvent(2, ModelRoute.STRONG_ADVICE, "strong", 2, 11.0)
        )
        await event_queue.put(ReplyTextDeltaEvent(2, "新策略来了！"))
        await event_queue.put(
            ReplyCompletedEvent(
                2,
                ModelRoute.STRONG_ADVICE,
                "strong",
                2,
                _dummy_reply_result("新策略来了！"),
                11.1,
            )
        )
        await asyncio.wait_for(reply_2_started.wait(), timeout=2.0)

        await event_queue.put(None)
        await asyncio.wait_for(run_task, timeout=2.0)

        self.assertEqual(player.clears, [1])
        self.assertEqual(
            provider.requested_texts,
            ["第一条旧回复还在播！", "新策略来了！"],
        )
        # Final enqueued chunks belong strictly to generation_id=1 (reply #2).
        self.assertTrue(
            any(gen_id == 1 for gen_id, _ in player.enqueued)
        )
        await consumer.aclose()

    async def test_5_mute_silences_immediately_skips_provider_and_unmute_resumes(
        self,
    ) -> None:
        provider = _FakeSpeechProvider()
        first_chunk, _gate = provider.arm_gate(0)
        player = _FakeAudioPlayer()
        consumer = SpeechConsumer(provider, player, TTSConfig())

        event_queue: asyncio.Queue[SessionEvent | None] = asyncio.Queue()
        run_task = asyncio.create_task(
            consumer.run(_push_events_from_queue(event_queue))
        )

        # Reply #1 starts playing, then user toggles mute -> immediate silence.
        await event_queue.put(
            ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 1, 10.0)
        )
        await event_queue.put(ReplyTextDeltaEvent(1, "先说一句测试静音！"))
        await asyncio.wait_for(first_chunk.wait(), timeout=2.0)

        is_muted = await consumer.toggle_mute()
        self.assertTrue(is_muted)
        self.assertTrue(consumer.stats().is_muted)
        self.assertFalse(player.is_playing())

        # Reply #2 arrives while muted -> must NOT call OpenRouter provider at all!
        await event_queue.put(
            ReplyStartedEvent(2, ModelRoute.FAST_COMPANION, "fast", 2, 11.0)
        )
        await event_queue.put(ReplyTextDeltaEvent(2, "静音期间绝不花钱调接口！"))
        await event_queue.put(
            ReplyCompletedEvent(
                2,
                ModelRoute.FAST_COMPANION,
                "fast",
                2,
                _dummy_reply_result("静音期间绝不花钱调接口！"),
                11.2,
            )
        )
        await asyncio.sleep(0.05)
        self.assertEqual(provider.requested_texts, ["先说一句测试静音！"])

        # Unmute -> reply #3 synthesizes normally!
        self.assertFalse(await consumer.toggle_mute())
        await event_queue.put(
            ReplyStartedEvent(3, ModelRoute.FAST_COMPANION, "fast", 3, 12.0)
        )
        await event_queue.put(ReplyTextDeltaEvent(3, "恢复语音啦！"))
        await event_queue.put(
            ReplyCompletedEvent(
                3,
                ModelRoute.FAST_COMPANION,
                "fast",
                3,
                _dummy_reply_result("恢复语音啦！"),
                12.2,
            )
        )
        await event_queue.put(None)
        await asyncio.wait_for(run_task, timeout=2.0)

        self.assertEqual(
            provider.requested_texts,
            ["先说一句测试静音！", "恢复语音啦！"],
        )
        await consumer.aclose()

    async def test_6_session_paused_status_silences_playing_tail(self) -> None:
        provider = _FakeSpeechProvider()
        first_chunk, _gate = provider.arm_gate(0)
        player = _FakeAudioPlayer()
        consumer = SpeechConsumer(provider, player, TTSConfig())

        event_queue: asyncio.Queue[SessionEvent | None] = asyncio.Queue()
        run_task = asyncio.create_task(
            consumer.run(_push_events_from_queue(event_queue))
        )

        await event_queue.put(
            ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 1, 10.0)
        )
        await event_queue.put(ReplyTextDeltaEvent(1, "暂停时应该立刻闭嘴！"))
        await asyncio.wait_for(first_chunk.wait(), timeout=2.0)

        await event_queue.put(
            SessionStatusEvent(SessionStatus.PAUSED, "user_paused", 10.5)
        )
        await event_queue.put(None)
        await asyncio.wait_for(run_task, timeout=2.0)

        self.assertEqual(player.clears, [1])
        self.assertFalse(player.is_playing())
        self.assertTrue(provider.streams_created[0].closed)
        await consumer.aclose()

    async def test_7_recoverable_tts_error_reports_and_continues_next_sentence(
        self,
    ) -> None:
        provider = _FakeSpeechProvider()
        provider.arm_open_error(0, TTSError("HTTP 503 temporary overload"))
        provider.arm_stream_error(1, TTSError("stream reset"))
        player = _FakeAudioPlayer()
        reported_errors: list[str] = []
        consumer = SpeechConsumer(
            provider,
            player,
            TTSConfig(),
            on_error=reported_errors.append,
        )

        async def _events() -> AsyncIterator[SessionEvent]:
            yield ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 1, 10.0)
            yield ReplyTextDeltaEvent(1, "第一句开流失败！第二句中途断流！第三句必须成功！")
            yield ReplyCompletedEvent(
                1,
                ModelRoute.FAST_COMPANION,
                "fast",
                1,
                _dummy_reply_result("第一句开流失败！第二句中途断流！第三句必须成功！"),
                10.5,
            )

        await consumer.run(_events())
        stats = consumer.stats()

        self.assertEqual(len(reported_errors), 2)
        self.assertIn("HTTP 503", reported_errors[0])
        self.assertIn("stream reset", reported_errors[1])
        self.assertEqual(stats.errors_count, 2)
        self.assertEqual(stats.sentences_synthesized, 1)
        self.assertEqual(
            provider.requested_texts,
            ["第一句开流失败！", "第二句中途断流！", "第三句必须成功！"],
        )
        await consumer.aclose()

    async def test_8_aclose_is_idempotent_and_cancels_running_tasks_cleanly(
        self,
    ) -> None:
        provider = _FakeSpeechProvider()
        first_chunk, _gate = provider.arm_gate(0)
        player = _FakeAudioPlayer()
        consumer = SpeechConsumer(
            provider,
            player,
            TTSConfig(),
            owns_provider=True,
            owns_player=True,
        )

        event_queue: asyncio.Queue[SessionEvent | None] = asyncio.Queue()
        run_task = asyncio.create_task(
            consumer.run(_push_events_from_queue(event_queue))
        )
        await event_queue.put(
            ReplyStartedEvent(1, ModelRoute.FAST_COMPANION, "fast", 1, 10.0)
        )
        await event_queue.put(ReplyTextDeltaEvent(1, "中途强制关停！"))
        await asyncio.wait_for(first_chunk.wait(), timeout=2.0)

        await consumer.aclose()
        await consumer.aclose()  # idempotent
        run_task.cancel()
        await asyncio.gather(run_task, return_exceptions=True)

        self.assertTrue(player.closed)
        self.assertTrue(provider.closed)
        self.assertTrue(provider.streams_created[0].closed)

    async def test_9_parallel_fanout_alongside_watch_session_text_subscriber(
        self,
    ) -> None:
        """Verify WatchSession.events() feeds both text consumer and SpeechConsumer in parallel."""

        class _OneFrameCapture:
            def __init__(self) -> None:
                self._alive = False
                self._frame = CapturedFrame(
                    image_bgr=np.zeros((64, 64, 3), dtype=np.uint8),
                    width=64,
                    height=64,
                    sequence=1,
                    captured_at=1.0,
                    wgc_timespan=0,
                )

            @property
            def is_alive(self) -> bool:
                return self._alive

            @property
            def window_closed(self) -> bool:
                return False

            async def start(self) -> None:
                self._alive = True

            async def stop(self) -> None:
                self._alive = False

            def latest_frame(self) -> CapturedFrame | None:
                return self._frame

            async def recent_frames(self, seconds: float) -> list[EncodedFrame]:
                return []

            async def recent_mp4(self, seconds: float) -> ClipResult:
                raise NotImplementedError

        class _SimpleEngine:
            async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
                del request
                yield TextDelta(text="直接拿下蓝鸟！")
                yield ReplyDone(result=_dummy_reply_result("直接拿下蓝鸟！"))

            async def aclose(self) -> None:
                return None

        provider = _FakeSpeechProvider()
        synth_started = provider.watch_call_start(0)
        player = _FakeAudioPlayer()
        consumer = SpeechConsumer(provider, player, TTSConfig())

        with tempfile.TemporaryDirectory() as temporary_directory:
            session = WatchSession(
                _OneFrameCapture(),
                _SimpleEngine(),
                SessionConfig(
                    game_name="The Bazaar",
                    games_directory=Path(temporary_directory),
                    interval_seconds=60.0,
                    enable_decision=False,
                    enable_state_updates=False,
                ),
            )
            printed_deltas: list[str] = []

            async def _text_subscriber() -> None:
                async for event in session.events():
                    if isinstance(event, ReplyTextDeltaEvent):
                        printed_deltas.append(event.text)

            text_task = asyncio.create_task(_text_subscriber())
            tts_task = asyncio.create_task(consumer.run(session.events()))
            await asyncio.sleep(0)

            await session.start()
            await asyncio.wait_for(synth_started.wait(), timeout=3.0)
            # Let Task B finish enqueuing the 2 chunks before stopping.
            await asyncio.sleep(0.05)
            await session.stop()
            await asyncio.gather(text_task, tts_task)
            await consumer.aclose()

            self.assertEqual(printed_deltas, ["直接拿下蓝鸟！"])
            self.assertEqual(provider.requested_texts, ["直接拿下蓝鸟！"])
            self.assertGreaterEqual(len(player.enqueued), 2)

    async def test_hot_updating_volume_and_tts_config_applies_immediately(self) -> None:
        provider = _FakeSpeechProvider()

        class _VolumeTrackingPlayer:
            def __init__(self) -> None:
                self.volumes: list[float] = []
                self.devices: list[str | None] = []
                self.enqueued: list[tuple[int, bytes]] = []

            def start(self, audio_spec: AudioSpec) -> None:
                del audio_spec

            def enqueue(self, pcm_bytes: bytes, *, generation_id: int) -> bool:
                self.enqueued.append((generation_id, pcm_bytes))
                return True

            def clear(self, *, new_generation_id: int) -> None:
                del new_generation_id

            def is_playing(self) -> bool:
                return False

            def buffered_seconds(self) -> float:
                return 0.0

            def set_volume(self, volume: float) -> None:
                self.volumes.append(volume)

            def set_output_device(self, device_name: str | None) -> None:
                self.devices.append(device_name)

            def close(self) -> None:
                return None

        player = _VolumeTrackingPlayer()
        consumer = SpeechConsumer(provider, player, TTSConfig(volume=1.0, speed=1.12))

        self.assertAlmostEqual(consumer.set_volume(0.65), 0.65)
        self.assertEqual(player.volumes, [0.65])

        updated = consumer.update_config(
            TTSConfig(
                model="microsoft/mai-voice-2.1-flash",
                voice="zh-CN-Mei:MAI-Voice-2.1-Flash",
                speed=1.35,
                volume=1.2,
                output_device="USB Headset",
            )
        )
        self.assertEqual(updated.voice, "zh-CN-Mei:MAI-Voice-2.1-Flash")
        self.assertEqual(player.volumes, [0.65, 1.2])
        self.assertEqual(player.devices, ["USB Headset"])

        event_queue: asyncio.Queue[SessionEvent | None] = asyncio.Queue()

        async def _events() -> AsyncIterator[SessionEvent]:
            while True:
                item = await event_queue.get()
                if item is None:
                    return
                yield item

        run_task = asyncio.create_task(consumer.run(_events()))
        await asyncio.sleep(0)

        await event_queue.put(
            ReplyStartedEvent(
                reply_id=1,
                route=ModelRoute.FAST_COMPANION,
                tier="fast",
                frame_sequence=1,
                timestamp_epoch=1.0,
            )
        )
        await event_queue.put(ReplyTextDeltaEvent(reply_id=1, text="这波打得太漂亮了！"))
        await event_queue.put(
            ReplyCompletedEvent(
                reply_id=1,
                route=ModelRoute.FAST_COMPANION,
                tier="fast",
                frame_sequence=1,
                result=_dummy_reply_result("这波打得太漂亮了！"),
                timestamp_epoch=2.0,
            )
        )
        await event_queue.put(None)
        await run_task
        await consumer.aclose()

        self.assertEqual(len(provider.requested_configs), 1)
        used_config = provider.requested_configs[0]
        self.assertEqual(used_config.model, "microsoft/mai-voice-2.1-flash")
        self.assertEqual(used_config.voice, "zh-CN-Mei:MAI-Voice-2.1-Flash")
        self.assertAlmostEqual(used_config.speed, 1.35)
        self.assertAlmostEqual(used_config.volume, 1.2)


if __name__ == "__main__":
    unittest.main()
