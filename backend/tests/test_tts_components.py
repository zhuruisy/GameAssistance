"""Offline unit tests for OpenRouterSpeechProvider, PcmRingQueue, SoundDevicePlayer, and factories."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import struct
import threading
import unittest
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import patch

import httpx2

from app.config import Settings
from app.tts import (
    AudioOutputDevice,
    AudioPlayer,
    AudioSpec,
    SpeechProvider,
    TTSConfig,
    TTSError,
    create_audio_player,
    create_speech_provider,
    create_tts_config,
)
from app.tts.openrouter import (
    OPENROUTER_SPEECH_URL,
    OpenRouterSpeechProvider,
    align_pcm_chunk,
    parse_pcm_content_type,
)
from app.tts.player import PcmRingQueue, SoundDevicePlayer, list_audio_output_devices


class _ControllableAsyncByteStream(httpx2.AsyncByteStream):
    """Fake streaming HTTP response body that tracks ``aclose()`` and supports gates."""

    def __init__(
        self,
        chunks: list[bytes],
        *,
        fail_after_index: int | None = None,
        gate: asyncio.Event | None = None,
        first_chunk_sent: asyncio.Event | None = None,
    ) -> None:
        self._chunks = chunks
        self._fail_after_index = fail_after_index
        self._gate = gate
        self._first_chunk_sent = first_chunk_sent
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for index, chunk in enumerate(self._chunks):
            yield chunk
            if index == 0 and self._first_chunk_sent is not None:
                self._first_chunk_sent.set()
            if index == 0 and self._gate is not None:
                await self._gate.wait()
            if self._fail_after_index is not None and index == self._fail_after_index:
                raise httpx2.ReadError("simulated mid-stream disconnect")

    async def aclose(self) -> None:
        self.closed = True


class TestParsePcmContentType(unittest.TestCase):
    def test_standard_header_and_reordered_quoted_parameters(self) -> None:
        fallback = AudioSpec(sample_rate_hz=24000, channels=1, sample_width_bytes=2)

        standard = parse_pcm_content_type(
            "audio/pcm;rate=24000;channels=1",
            fallback_spec=fallback,
        )
        self.assertEqual(standard, AudioSpec(24000, 1, 2))

        reordered = parse_pcm_content_type(
            'AUDIO/L16 ; Channels="2" ; Rate="48000" ; bits=16',
            fallback_spec=fallback,
        )
        self.assertEqual(reordered, AudioSpec(48000, 2, 2))

        partial = parse_pcm_content_type(
            "audio/pcm; sample_rate=16000",
            fallback_spec=fallback,
        )
        self.assertEqual(partial, AudioSpec(16000, 1, 2))

    def test_missing_or_malformed_headers_fall_back_safely(self) -> None:
        fallback = AudioSpec(sample_rate_hz=24000, channels=1, sample_width_bytes=2)

        for header in (
            "",
            "   ",
            "application/octet-stream",
            "audio/pcm;rate=abc;channels=-2;bits=13",
            "audio/pcm;rate=0;channels=0",
        ):
            with self.subTest(header=header):
                self.assertEqual(
                    parse_pcm_content_type(header, fallback_spec=fallback),
                    fallback,
                )


class TestAlignPcmChunk(unittest.TestCase):
    def test_odd_byte_mono_splitting_and_reassembly(self) -> None:
        aligned_1, pending_1 = align_pcm_chunk(b"\x01\x02\x03", b"", frame_bytes=2)
        self.assertEqual(aligned_1, b"\x01\x02")
        self.assertEqual(pending_1, b"\x03")

        aligned_2, pending_2 = align_pcm_chunk(b"\x04\x05\x06", pending_1, frame_bytes=2)
        self.assertEqual(aligned_2, b"\x03\x04\x05\x06")
        self.assertEqual(pending_2, b"")

        aligned_3, pending_3 = align_pcm_chunk(b"\x07", pending_2, frame_bytes=2)
        self.assertEqual(aligned_3, b"")
        self.assertEqual(pending_3, b"\x07")

    def test_stereo_four_byte_frame_alignment(self) -> None:
        aligned_1, pending_1 = align_pcm_chunk(b"12345", b"", frame_bytes=4)
        self.assertEqual(aligned_1, b"1234")
        self.assertEqual(pending_1, b"5")

        aligned_2, pending_2 = align_pcm_chunk(b"67", pending_1, frame_bytes=4)
        self.assertEqual(aligned_2, b"")
        self.assertEqual(pending_2, b"567")

        aligned_3, pending_3 = align_pcm_chunk(b"890ab", pending_2, frame_bytes=4)
        self.assertEqual(aligned_3, b"567890ab")
        self.assertEqual(pending_3, b"")

    def test_empty_and_invalid_frame_bytes(self) -> None:
        self.assertEqual(align_pcm_chunk(b"", b"", frame_bytes=2), (b"", b""))
        for bad_frame_bytes in (0, -2, True):
            with self.subTest(bad_frame_bytes=bad_frame_bytes):
                with self.assertRaises(ValueError):
                    align_pcm_chunk(b"\x01\x02", b"", frame_bytes=bad_frame_bytes)  # type: ignore[arg-type]


class TestOpenRouterSpeechProvider(unittest.IsolatedAsyncioTestCase):
    async def test_validates_request_payload_headers_content_type_and_alignment(self) -> None:
        captured_requests: list[httpx2.Request] = []
        raw_pcm = struct.pack("<6h", 100, -200, 300, -400, 500, -600)
        # Deliberately split at odd byte boundaries: 3 + 2 + 4 + 3 = 12 bytes.
        byte_stream = _ControllableAsyncByteStream(
            [raw_pcm[:3], raw_pcm[3:5], raw_pcm[5:9], raw_pcm[9:]]
        )

        def handler(request: httpx2.Request) -> httpx2.Response:
            captured_requests.append(request)
            return httpx2.Response(
                status_code=200,
                headers={"Content-Type": "audio/pcm; rate=16000; channels=1"},
                stream=byte_stream,
            )

        transport = httpx2.MockTransport(handler)
        async with httpx2.AsyncClient(transport=transport) as mock_client:
            provider = OpenRouterSpeechProvider(
                "sk-or-secret-test-key",
                http_client=mock_client,
            )
            self.assertIsInstance(provider, SpeechProvider)
            self.assertNotIn("sk-or-secret-test-key", repr(provider))

            config = TTSConfig(speed=1.15, instructions="轻松自然地聊")
            pcm_stream = await provider.synthesize_stream("直接拿下蓝鸟！", config)

            self.assertEqual(pcm_stream.audio_spec, AudioSpec(16000, 1, 2))
            self.assertEqual(provider.last_content_type, "audio/pcm; rate=16000; channels=1")

            emitted_chunks: list[bytes] = []
            async for chunk in pcm_stream.chunks:
                self.assertEqual(len(chunk) % 2, 0)
                emitted_chunks.append(chunk)

            self.assertEqual(b"".join(emitted_chunks), raw_pcm)
            self.assertTrue(byte_stream.closed)

            await provider.aclose()
            # Caller-injected client must NOT be closed by provider.aclose().
            self.assertFalse(mock_client.is_closed)

        self.assertEqual(len(captured_requests), 1)
        sent = captured_requests[0]
        self.assertEqual(str(sent.url), OPENROUTER_SPEECH_URL)
        self.assertEqual(sent.headers["authorization"], "Bearer sk-or-secret-test-key")
        self.assertEqual(sent.headers["x-title"], "GameAssistance")
        self.assertIn("http-referer", sent.headers)

        body = json.loads(sent.content.decode("utf-8"))
        self.assertEqual(body["model"], config.model)
        self.assertEqual(body["voice"], config.voice)
        self.assertEqual(body["input"], "直接拿下蓝鸟！")
        self.assertEqual(body["response_format"], "pcm")
        self.assertAlmostEqual(body["speed"], 1.15)
        self.assertEqual(body["instructions"], "轻松自然地聊")

    async def test_default_speed_omits_optional_speed_and_instructions_fields(self) -> None:
        captured_bodies: list[dict[str, Any]] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            captured_bodies.append(json.loads(request.content.decode("utf-8")))
            return httpx2.Response(
                status_code=200,
                headers={"Content-Type": "audio/pcm"},
                stream=_ControllableAsyncByteStream([b"\x00\x00"]),
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as mock_client:
            provider = OpenRouterSpeechProvider("sk-or-key", http_client=mock_client)
            pcm_stream = await provider.synthesize_stream("你好", TTSConfig(speed=1.0))
            self.assertEqual(pcm_stream.audio_spec, AudioSpec(24000, 1, 2))
            async for _ in pcm_stream.chunks:
                pass

            default_stream = await provider.synthesize_stream("你好", TTSConfig())
            async for _ in default_stream.chunks:
                pass

        self.assertNotIn("speed", captured_bodies[0])
        self.assertNotIn("instructions", captured_bodies[0])
        self.assertAlmostEqual(captured_bodies[1]["speed"], 1.12)
        self.assertNotIn("instructions", captured_bodies[1])

    async def test_non_200_raises_tts_error_without_leaking_api_key(self) -> None:
        secret_key = "sk-or-super-secret-value-999"
        error_stream = _ControllableAsyncByteStream(
            [f'{{"error": "invalid token {secret_key}"}}'.encode("utf-8")]
        )

        def handler(request: httpx2.Request) -> httpx2.Response:
            del request
            return httpx2.Response(status_code=401, stream=error_stream)

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as mock_client:
            provider = OpenRouterSpeechProvider(secret_key, http_client=mock_client)
            with self.assertRaises(TTSError) as raised:
                await provider.synthesize_stream("测试", TTSConfig())

        error_text = str(raised.exception)
        self.assertIn("HTTP 401", error_text)
        self.assertNotIn(secret_key, error_text)
        self.assertIn("[REDACTED]", error_text)
        self.assertTrue(error_stream.closed)

    async def test_stream_cancellation_closes_http_response(self) -> None:
        gate = asyncio.Event()
        first_chunk_received = asyncio.Event()
        byte_stream = _ControllableAsyncByteStream(
            [b"\x01\x02\x03\x04", b"\x05\x06\x07\x08"],
            gate=gate,
        )

        def handler(request: httpx2.Request) -> httpx2.Response:
            del request
            return httpx2.Response(
                status_code=200,
                headers={"Content-Type": "audio/pcm;rate=24000;channels=1"},
                stream=byte_stream,
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as mock_client:
            provider = OpenRouterSpeechProvider("sk-or-key", http_client=mock_client)
            pcm_stream = await provider.synthesize_stream("测试打断", TTSConfig())

            received: list[bytes] = []

            async def _consume() -> None:
                async with contextlib.aclosing(pcm_stream.chunks):
                    async for chunk in pcm_stream.chunks:
                        received.append(chunk)
                        first_chunk_received.set()

            consumer_task = asyncio.create_task(_consume())
            await asyncio.wait_for(first_chunk_received.wait(), timeout=2.0)
            consumer_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await consumer_task

            self.assertEqual(received, [b"\x01\x02\x03\x04"])
            self.assertTrue(byte_stream.closed)

    async def test_unstarted_stream_aclose_still_closes_http_response(self) -> None:
        byte_stream = _ControllableAsyncByteStream([b"\x01\x02\x03\x04"])

        def handler(request: httpx2.Request) -> httpx2.Response:
            del request
            return httpx2.Response(
                status_code=200,
                headers={"Content-Type": "audio/pcm;rate=24000;channels=1"},
                stream=byte_stream,
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as mock_client:
            provider = OpenRouterSpeechProvider("sk-or-key", http_client=mock_client)
            pcm_stream = await provider.synthesize_stream("尚未迭代就被取消", TTSConfig())
            await pcm_stream.chunks.aclose()  # type: ignore[attr-defined]
            self.assertTrue(byte_stream.closed)

    async def test_mid_stream_read_error_becomes_tts_error_and_closes_response(self) -> None:
        byte_stream = _ControllableAsyncByteStream(
            [b"\x01\x02", b"\x03\x04"],
            fail_after_index=0,
        )

        def handler(request: httpx2.Request) -> httpx2.Response:
            del request
            return httpx2.Response(
                status_code=200,
                headers={"Content-Type": "audio/pcm;rate=24000;channels=1"},
                stream=byte_stream,
            )

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as mock_client:
            provider = OpenRouterSpeechProvider("sk-or-key", http_client=mock_client)
            pcm_stream = await provider.synthesize_stream("测试断连", TTSConfig())
            with self.assertRaises(TTSError):
                async for _ in pcm_stream.chunks:
                    pass
            self.assertTrue(byte_stream.closed)

    async def test_rejects_empty_text_non_pcm_format_and_closed_provider(self) -> None:
        with self.assertRaises(TTSError):
            OpenRouterSpeechProvider("   ")

        provider = OpenRouterSpeechProvider("sk-or-key")
        with self.assertRaises(TTSError):
            await provider.synthesize_stream("   ", TTSConfig())
        with self.assertRaises(TTSError):
            await provider.synthesize_stream("你好", TTSConfig(response_format="mp3"))

        await provider.aclose()
        await provider.aclose()  # idempotent
        with self.assertRaises(TTSError):
            await provider.synthesize_stream("你好", TTSConfig())


class TestPcmRingQueue(unittest.TestCase):
    def test_sequential_read_across_chunk_boundaries_and_underrun_padding(self) -> None:
        audio_spec = AudioSpec(sample_rate_hz=1000, channels=1, sample_width_bytes=2)
        ring_queue = PcmRingQueue(
            audio_spec,
            fade_out_milliseconds=0.0,
            pre_roll_milliseconds=0.0,
            underrun_fade_milliseconds=0.0,
        )

        chunk_a = struct.pack("<3h", 10, 20, 30)  # 6 bytes
        chunk_b = struct.pack("<2h", 40, 50)      # 4 bytes

        self.assertTrue(ring_queue.enqueue(chunk_a, generation_id=0))
        self.assertTrue(ring_queue.enqueue(chunk_b, generation_id=0))
        self.assertEqual(ring_queue.buffered_bytes, 10)
        self.assertAlmostEqual(ring_queue.buffered_seconds(), 10 / 2000)
        self.assertTrue(ring_queue.is_playing())

        # Read 4 bytes (2 samples) -> advances read_offset inside chunk_a to 4.
        block_1 = bytearray(4)
        consumed_1 = ring_queue.read_into(block_1)
        self.assertEqual(consumed_1, 4)
        self.assertEqual(struct.unpack("<2h", block_1), (10, 20))
        self.assertEqual(ring_queue.read_offset, 4)
        self.assertEqual(ring_queue.buffered_bytes, 6)

        # Read 8 bytes (4 samples) -> crosses chunk_a tail (2 B) + chunk_b (4 B) + 2 B silence pad.
        block_2 = bytearray(8)
        consumed_2 = ring_queue.read_into(block_2)
        self.assertEqual(consumed_2, 6)
        self.assertEqual(struct.unpack("<4h", block_2), (30, 40, 50, 0))
        self.assertEqual(ring_queue.read_offset, 0)
        self.assertEqual(ring_queue.buffered_bytes, 0)
        self.assertEqual(ring_queue.total_bytes_played, 10)
        self.assertFalse(ring_queue.is_playing())

    def test_generation_id_rejects_stale_chunks_and_alignment_is_enforced(self) -> None:
        audio_spec = AudioSpec(sample_rate_hz=24000, channels=1, sample_width_bytes=2)
        ring_queue = PcmRingQueue(audio_spec, initial_generation_id=3)

        self.assertFalse(ring_queue.enqueue(b"\x01\x02", generation_id=2))
        self.assertFalse(ring_queue.enqueue(b"\x01\x02", generation_id=4))
        self.assertEqual(ring_queue.buffered_bytes, 0)

        self.assertTrue(ring_queue.enqueue(b"\x01\x02", generation_id=3))
        self.assertEqual(ring_queue.buffered_bytes, 2)

        with self.assertRaises(ValueError):
            ring_queue.enqueue(b"\x01\x02\x03", generation_id=3)

    def test_clear_resets_state_and_produces_monotonic_fade_out_ramp(self) -> None:
        # 1000 Hz * 5 ms = exact 5 fade frames.
        audio_spec = AudioSpec(sample_rate_hz=1000, channels=1, sample_width_bytes=2)

        for last_sample in (10000, -10000):
            with self.subTest(last_sample=last_sample):
                ring_queue = PcmRingQueue(
                    audio_spec,
                    fade_out_milliseconds=5.0,
                    pre_roll_milliseconds=0.0,
                    underrun_fade_milliseconds=0.0,
                )
                self.assertEqual(ring_queue.fade_out_frames, 5)

                ring_queue.enqueue(
                    struct.pack("<4h", 1000, 2000, last_sample, 9999),
                    generation_id=0,
                )
                # Consume first 3 samples so last_sample is the active speaker level.
                first_block = bytearray(6)
                ring_queue.read_into(first_block)
                self.assertEqual(ring_queue.read_offset, 6)
                self.assertEqual(ring_queue.buffered_bytes, 2)

                # Interrupt -> drops remaining sample, resets offset, arms 5-frame fade-out.
                ring_queue.clear(new_generation_id=1)
                self.assertEqual(ring_queue.current_generation_id, 1)
                self.assertEqual(ring_queue.read_offset, 0)
                self.assertEqual(ring_queue.buffered_bytes, 0)
                self.assertTrue(ring_queue.is_playing())  # fade frames still pending

                # Stale generation 0 chunk arriving late is dropped silently.
                self.assertFalse(ring_queue.enqueue(b"\x10\x20", generation_id=0))

                # Read 8 frames (5 fade + 3 silence): expect exact linear decay to 0.
                fade_block = bytearray(16)
                ring_queue.read_into(fade_block)
                samples = struct.unpack("<8h", fade_block)
                expected_sign = 1 if last_sample > 0 else -1
                expected_ramp = (
                    expected_sign * 8000,
                    expected_sign * 6000,
                    expected_sign * 4000,
                    expected_sign * 2000,
                    0,
                    0,
                    0,
                    0,
                )
                self.assertEqual(samples, expected_ramp)
                self.assertFalse(ring_queue.is_playing())

    def test_clear_fade_spans_multiple_blocks_and_transitions_cleanly_to_new_generation(
        self,
    ) -> None:
        audio_spec = AudioSpec(sample_rate_hz=1000, channels=2, sample_width_bytes=2)
        ring_queue = PcmRingQueue(
            audio_spec,
            fade_out_milliseconds=4.0,
            pre_roll_milliseconds=0.0,
            underrun_fade_milliseconds=0.0,
        )  # 4 stereo frames

        ring_queue.enqueue(struct.pack("<2h", 8000, -4000), generation_id=0)
        ring_queue.read_into(bytearray(4))

        ring_queue.clear(new_generation_id=1)
        # Enqueue new generation audio immediately after clear().
        ring_queue.enqueue(struct.pack("<2h", 1234, -5678), generation_id=1)

        # Read 2 frames first (half of fade-out).
        part_1 = bytearray(8)
        ring_queue.read_into(part_1)
        self.assertEqual(struct.unpack("<4h", part_1), (6000, -3000, 4000, -2000))

        # Read 4 frames next: remaining 2 fade frames (down to 0, 0) + 1 new gen frame + 1 silence.
        part_2 = bytearray(16)
        consumed = ring_queue.read_into(part_2)
        self.assertEqual(consumed, 4)
        self.assertEqual(
            struct.unpack("<8h", part_2),
            (2000, -1000, 0, 0, 1234, -5678, 0, 0),
        )

    def test_clear_while_silent_does_not_arm_fade(self) -> None:
        ring_queue = PcmRingQueue(AudioSpec(), fade_out_milliseconds=5.0)
        ring_queue.enqueue(struct.pack("<4h", 1000, 2000, 3000, 4000), generation_id=0)
        # Clear before any audio was ever read by callback -> speaker was at 0.
        ring_queue.clear(new_generation_id=1)
        self.assertFalse(ring_queue.is_playing())

    def test_pre_roll_holds_until_threshold_and_utterance_complete_flushes_short_clip(
        self,
    ) -> None:
        # 1000 Hz * 80 ms = 80 frames = 160 bytes pre-roll threshold.
        audio_spec = AudioSpec(sample_rate_hz=1000, channels=1, sample_width_bytes=2)
        ring_queue = PcmRingQueue(
            audio_spec,
            fade_out_milliseconds=0.0,
            pre_roll_milliseconds=80.0,
            underrun_fade_milliseconds=0.0,
        )
        self.assertEqual(ring_queue.pre_roll_bytes, 160)
        self.assertTrue(ring_queue.is_buffering)

        # Enqueue 40 frames (80 bytes < 160 bytes): callback stays silent and keeps bytes buffered.
        first_half = struct.pack("<40h", *([1200] * 40))
        ring_queue.enqueue(first_half, generation_id=0)
        block = bytearray(40)
        consumed_while_buffering = ring_queue.read_into(block)
        self.assertEqual(consumed_while_buffering, 0)
        self.assertEqual(bytes(block), b"\x00" * 40)
        self.assertEqual(ring_queue.buffered_bytes, 80)
        self.assertTrue(ring_queue.is_buffering)

        # Enqueue second 40 frames (total 160 bytes >= 160 bytes): playback begins smoothly.
        ring_queue.enqueue(struct.pack("<40h", *([1200] * 40)), generation_id=0)
        consumed_ready = ring_queue.read_into(block)
        self.assertEqual(consumed_ready, 40)
        self.assertFalse(ring_queue.is_buffering)
        self.assertEqual(struct.unpack("<20h", block), (1200,) * 20)

        # Start a brand-new ultra-short utterance (< 80 ms) on generation 1 and mark complete.
        ring_queue.clear(new_generation_id=1)
        self.assertTrue(ring_queue.is_buffering)
        tiny_utterance = struct.pack("<3h", 500, 600, 700)
        ring_queue.enqueue(tiny_utterance, generation_id=1)
        # Still buffering before mark_utterance_complete().
        self.assertEqual(ring_queue.read_into(bytearray(6)), 0)
        # Stale generation mark_utterance_complete() is ignored.
        self.assertFalse(ring_queue.mark_utterance_complete(generation_id=0))
        self.assertTrue(ring_queue.is_buffering)
        # Active generation flush immediately releases the short utterance.
        self.assertTrue(ring_queue.mark_utterance_complete(generation_id=1))
        short_out = bytearray(6)
        self.assertEqual(ring_queue.read_into(short_out), 6)
        self.assertEqual(struct.unpack("<3h", short_out), (500, 600, 700))
        self.assertEqual(ring_queue.underrun_count, 0)

    def test_mid_utterance_underrun_ramps_down_rearms_preroll_and_ramps_up_on_recovery(
        self,
    ) -> None:
        # 1000 Hz: 4 ms pre-roll (4 frames = 8 B), 4 ms underrun fade (4 frames).
        audio_spec = AudioSpec(sample_rate_hz=1000, channels=1, sample_width_bytes=2)
        ring_queue = PcmRingQueue(
            audio_spec,
            pre_roll_milliseconds=4.0,
            underrun_fade_milliseconds=4.0,
        )
        # Enqueue 4 frames (hits pre-roll), read 8 frames -> triggers mid-utterance underrun!
        ring_queue.enqueue(struct.pack("<4h", 4000, 6000, 8000, 10000), generation_id=0)
        underrun_block = bytearray(16)
        consumed = ring_queue.read_into(underrun_block)
        self.assertEqual(consumed, 8)
        self.assertEqual(ring_queue.underrun_count, 1)
        self.assertTrue(ring_queue.is_buffering)
        # Expect 4 audio samples followed by 4 linear ramp-down samples (7500, 5000, 2500, 0) — zero hard click!
        self.assertEqual(
            struct.unpack("<8h", underrun_block),
            (4000, 6000, 8000, 10000, 7500, 5000, 2500, 0),
        )

        # Partial arrival (2 frames < 4-frame pre-roll) waits silently before resuming.
        ring_queue.enqueue(struct.pack("<2h", 8000, 8000), generation_id=0)
        self.assertEqual(ring_queue.read_into(bytearray(4)), 0)
        self.assertTrue(ring_queue.is_buffering)

        # Next 2 frames hit pre-roll -> resumes with 4-frame linear fade-in (2000, 4000, 6000, 8000)!
        ring_queue.enqueue(struct.pack("<2h", 8000, 8000), generation_id=0)
        recovery_block = bytearray(8)
        self.assertEqual(ring_queue.read_into(recovery_block), 8)
        self.assertFalse(ring_queue.is_buffering)
        self.assertEqual(
            struct.unpack("<4h", recovery_block),
            (2000, 4000, 6000, 8000),
        )

    def test_concurrent_producer_and_callback_reader_thread_safety(self) -> None:
        ring_queue = PcmRingQueue(AudioSpec(24000, 1, 2), fade_out_milliseconds=5.0)
        errors: list[Exception] = []
        stop_flag = threading.Event()
        chunk = struct.pack("<240h", *([500] * 240))

        def reader_thread() -> None:
            out_buffer = bytearray(960)
            try:
                while not stop_flag.is_set():
                    ring_queue.read_into(out_buffer)
            except Exception as error:
                errors.append(error)

        worker = threading.Thread(target=reader_thread, daemon=True)
        worker.start()
        try:
            for generation_id in range(5):
                ring_queue.clear(new_generation_id=generation_id)
                for _ in range(30):
                    ring_queue.enqueue(chunk, generation_id=generation_id)
        finally:
            stop_flag.set()
            worker.join(timeout=2.0)

        self.assertEqual(errors, [])


class _FakeRawOutputStream:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.started = False
        self.stopped = False
        self.closed = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.closed = True


class _FakeWasapiSettings:
    def __init__(self, *, exclusive: bool, auto_convert: bool) -> None:
        self.exclusive = exclusive
        self.auto_convert = auto_convert


class _FakeSoundDeviceModule:
    def __init__(self, *, fail_wasapi: bool = False, fail_all: bool = False) -> None:
        self.fail_wasapi = fail_wasapi
        self.fail_all = fail_all
        self.WasapiSettings = _FakeWasapiSettings
        self.created_streams: list[_FakeRawOutputStream] = []
        self._devices: list[dict[str, Any]] = [
            {"name": "Input Mic", "hostapi": 0, "max_output_channels": 0},
            {"name": "MME Speakers", "hostapi": 0, "max_output_channels": 2},
            {"name": "USB Headset", "hostapi": 1, "max_output_channels": 2},
            {"name": "Fake Output Device #3", "hostapi": 1, "max_output_channels": 2},
            {"name": "Fake Output Device #4", "hostapi": 1, "max_output_channels": 2},
            {"name": "Fake Output Device #5", "hostapi": 1, "max_output_channels": 2},
            {"name": "Fake Output Device #6", "hostapi": 1, "max_output_channels": 2},
            {"name": "Fake Output Device #7", "hostapi": 1, "max_output_channels": 2},
            {"name": "OBS Virtual Cable", "hostapi": 1, "max_output_channels": 2},
        ]

    def query_hostapis(self) -> list[dict[str, Any]]:
        return [
            {"name": "MME", "default_output_device": 1},
            {"name": "Windows WASAPI", "default_output_device": 7},
        ]

    def query_devices(
        self, device: int | None = None, kind: str | None = None
    ) -> Any:
        del kind
        if device is None:
            return list(self._devices)
        if 0 <= device < len(self._devices):
            return dict(self._devices[device])
        return {"name": f"Fake Output Device #{device}"}

    def RawOutputStream(self, **kwargs: Any) -> _FakeRawOutputStream:
        if self.fail_all:
            raise RuntimeError("no audio device")
        if self.fail_wasapi and kwargs.get("extra_settings") is not None:
            raise RuntimeError("WASAPI rejected")
        stream = _FakeRawOutputStream(**kwargs)
        self.created_streams.append(stream)
        return stream


class TestSoundDevicePlayerAndFactories(unittest.TestCase):
    def test_sound_device_player_uses_wasapi_shared_and_reuses_stream(self) -> None:
        fake_sd = _FakeSoundDeviceModule()
        player = SoundDevicePlayer(sounddevice_module=fake_sd)
        self.assertIsInstance(player, AudioPlayer)

        spec_24k = AudioSpec(24000, 1, 2)
        player.start(spec_24k)
        self.assertTrue(player.used_wasapi_shared)
        self.assertEqual(player.device_name, "Fake Output Device #7")
        self.assertEqual(len(fake_sd.created_streams), 1)

        stream_1 = fake_sd.created_streams[0]
        self.assertEqual(stream_1.kwargs["samplerate"], 24000)
        self.assertEqual(stream_1.kwargs["blocksize"], 480)
        self.assertEqual(stream_1.kwargs["device"], 7)
        self.assertFalse(stream_1.kwargs["extra_settings"].exclusive)
        self.assertTrue(stream_1.kwargs["extra_settings"].auto_convert)

        # Calling start with identical AudioSpec keeps stream open.
        player.start(spec_24k)
        self.assertEqual(len(fake_sd.created_streams), 1)

        # Enqueue & mark short utterance complete, then drive fake PortAudio C callback directly.
        self.assertTrue(player.enqueue(struct.pack("<2h", 111, -222), generation_id=0))
        self.assertTrue(player.mark_utterance_complete(generation_id=0))
        out_buffer = bytearray(8)
        stream_1.kwargs["callback"](out_buffer, 4, None, 0)
        unpacked = struct.unpack("<4h", out_buffer)
        self.assertEqual(unpacked[:2], (111, -222))
        # Trailing micro-fade smoothly decays from -222 instead of jumping straight to 0.
        self.assertLess(unpacked[2], 0)
        self.assertGreater(unpacked[2], -222)

        # Changing AudioSpec preserves generation_id and cleanly reopens stream.
        player.clear(new_generation_id=5)
        player.start(AudioSpec(48000, 1, 2))
        self.assertTrue(stream_1.closed)
        self.assertEqual(len(fake_sd.created_streams), 2)
        self.assertEqual(fake_sd.created_streams[1].kwargs["blocksize"], 960)
        self.assertFalse(player.enqueue(b"\x01\x02", generation_id=0))
        self.assertTrue(player.enqueue(b"\x01\x02", generation_id=5))

        player.close()
        player.close()  # idempotent
        self.assertTrue(fake_sd.created_streams[1].closed)

    def test_sound_device_player_falls_back_when_wasapi_rejected_and_errors_when_all_fail(
        self,
    ) -> None:
        fallback_sd = _FakeSoundDeviceModule(fail_wasapi=True)
        player = SoundDevicePlayer(sounddevice_module=fallback_sd)
        player.start(AudioSpec())
        self.assertFalse(player.used_wasapi_shared)
        self.assertNotIn("extra_settings", fallback_sd.created_streams[0].kwargs)
        player.close()

        broken_sd = _FakeSoundDeviceModule(fail_all=True)
        broken_player = SoundDevicePlayer(sounddevice_module=broken_sd)
        with self.assertRaises(TTSError):
            broken_player.start(AudioSpec())

    def test_lazy_factories_build_config_and_require_openrouter_key(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings(_env_file=None)

        config = create_tts_config(settings, voice="custom_voice", speed=1.2)
        self.assertEqual(config.voice, "custom_voice")
        self.assertAlmostEqual(config.speed, 1.2)

        with self.assertRaises(TTSError):
            create_speech_provider(settings)

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-fake"}, clear=True):
            settings_with_key = Settings(_env_file=None)

        provider = create_speech_provider(settings_with_key)
        self.assertIsInstance(provider, OpenRouterSpeechProvider)
        asyncio.run(provider.aclose())

        player = create_audio_player()
        self.assertIsInstance(player, SoundDevicePlayer)
        player.close()

    def test_pcm_ring_queue_smooth_volume_scaling_and_clamping(self) -> None:
        spec = AudioSpec(sample_rate_hz=1000, channels=1, sample_width_bytes=2)
        ring_queue = PcmRingQueue(
            spec,
            initial_volume=0.5,
            volume_ramp_milliseconds=4.0,
            fade_out_milliseconds=0.0,
            pre_roll_milliseconds=0.0,
            underrun_fade_milliseconds=0.0,
        )
        # Constant 20000 amplitude scaled by 0.5 -> 10000.
        ring_queue.enqueue(struct.pack("<4h", 20000, 20000, 20000, 20000), generation_id=0)
        buffer_half = bytearray(8)
        ring_queue.read_into(buffer_half)
        self.assertEqual(struct.unpack("<4h", buffer_half), (10000, 10000, 10000, 10000))

        # Smooth ramp from 0.5 -> 1.5 over 4 frames (clamped at 32767 for large samples).
        ring_queue.set_volume(1.5)
        self.assertAlmostEqual(ring_queue.volume, 1.5)
        ring_queue.enqueue(struct.pack("<6h", 20000, 20000, 20000, 20000, 30000, -30000), generation_id=0)
        buffer_boost = bytearray(12)
        ring_queue.read_into(buffer_boost)
        samples = struct.unpack("<6h", buffer_boost)
        # Ramp steps: 0.75 (15000), 1.0 (20000), 1.25 (25000), 1.5 (30000), then clamped +/-32767.
        self.assertEqual(samples[:4], (15000, 20000, 25000, 30000))
        self.assertEqual(samples[4], 32767)
        self.assertEqual(samples[5], -32768)

        # Volume 0.0 outputs complete silence.
        ring_queue_silent = PcmRingQueue(
            spec,
            initial_volume=0.0,
            volume_ramp_milliseconds=0.0,
            pre_roll_milliseconds=0.0,
            underrun_fade_milliseconds=0.0,
        )
        ring_queue_silent.enqueue(struct.pack("<2h", 12345, -12345), generation_id=0)
        buffer_zero = bytearray(4)
        ring_queue_silent.read_into(buffer_zero)
        self.assertEqual(struct.unpack("<2h", buffer_zero), (0, 0))

    def test_sound_device_player_selects_named_device_falls_back_and_lists_wasapi_devices(
        self,
    ) -> None:
        fake_sd = _FakeSoundDeviceModule()
        devices = list_audio_output_devices(fake_sd)
        self.assertTrue(len(devices) >= 3)
        self.assertIsInstance(devices[0], AudioOutputDevice)
        self.assertTrue(devices[0].is_default)
        self.assertEqual(devices[0].name, "Fake Output Device #7")
        self.assertTrue(all(device.is_wasapi for device in devices))
        self.assertNotIn("Input Mic", [device.name for device in devices])

        # Exact/case-insensitive match picks USB Headset (index 2).
        player = SoundDevicePlayer(
            initial_volume=0.5,
            output_device_name="usb headset",
            sounddevice_module=fake_sd,
        )
        player.start(AudioSpec(24000, 1, 2))
        self.assertEqual(fake_sd.created_streams[0].kwargs["device"], 2)
        self.assertEqual(player.device_name, "USB Headset")
        self.assertAlmostEqual(player.volume, 0.5)

        # Live set_volume propagates immediately to the active ring queue.
        player.set_volume(1.25)
        self.assertAlmostEqual(player.volume, 1.25)
        self.assertAlmostEqual(player._ring_queue.volume, 1.25)  # type: ignore[union-attr]

        # Switching to an unplugged device gracefully falls back to default WASAPI #7.
        player.set_output_device("Unplugged Phantom Headset")
        self.assertTrue(fake_sd.created_streams[0].closed)
        player.start(AudioSpec(24000, 1, 2))
        self.assertEqual(fake_sd.created_streams[1].kwargs["device"], 7)
        self.assertEqual(player.device_name, "Fake Output Device #7")
        player.close()


if __name__ == "__main__":
    unittest.main()
