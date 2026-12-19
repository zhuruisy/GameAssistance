"""Unit and cross-process stress tests for SharedFrameBuffer, VideoRingBuffer, and scaled_size."""

from __future__ import annotations

import io
import math
import multiprocessing
import statistics
import threading
import time
import unittest
from typing import Any

import av
import cv2
import numpy as np

from app.capture import (
    CapturedFrame,
    CaptureError,
    ClipResult,
    EncodedFrame,
    SharedFrameBuffer,
    VideoRingBuffer,
)
from app.encode import newest_capture, scaled_size

# Alternating resolutions for the cross-process Seqlock stress test.
STRESS_RESOLUTIONS: tuple[tuple[int, int], ...] = (
    (1280, 720),   # 16:9 standard
    (720, 1280),   # 9:16 portrait
    (1280, 1024),  # 5:4
    (640, 480),    # 4:3
    (1279, 719),   # odd DPI dimensions
)


def _bgr_for(frame_number: int, salt: int) -> tuple[int, int, int]:
    """Deterministic BGR color tuple tied to ``(frame_number, salt)``."""
    return (
        (frame_number * 37 + salt * 53 + 5) & 0xFF,
        (frame_number * 73 + salt * 97 + 11) & 0xFF,
        (frame_number * 131 + salt * 17 + 29) & 0xFF,
    )


def _make_marked_frame(frame_number: int, width: int, height: int) -> np.ndarray:
    """Create a BGR frame with frame-bound markers on first, middle, and last rows."""
    base_blue, base_green, base_red = _bgr_for(frame_number, salt=0)
    image = np.empty((height, width, 3), dtype=np.uint8)
    image[:, :, 0] = base_blue
    image[:, :, 1] = base_green
    image[:, :, 2] = base_red

    tag = np.frombuffer(frame_number.to_bytes(4, "little"), dtype=np.uint8)
    for role, row_index in ((1, 0), (2, height // 2), (3, height - 1)):
        row = image[row_index]
        blue, green, red = _bgr_for(frame_number, salt=role)
        row[:, 0] = blue
        row[:, 1] = green
        row[:, 2] = red
        flat_row = row.reshape(-1)
        flat_row[:4] = tag
        flat_row[-4:] = tag

    return image


def _verify_marked_frame(frame: CapturedFrame) -> str | None:
    """Return an error description if ``frame`` is torn or inconsistent, else None."""
    frame_number = frame.sequence
    expected_width, expected_height = STRESS_RESOLUTIONS[
        (frame_number - 1) % len(STRESS_RESOLUTIONS)
    ]
    if (frame.width, frame.height) != (expected_width, expected_height):
        return (
            f"sequence={frame_number}: resolution mismatch "
            f"{frame.width}x{frame.height} != {expected_width}x{expected_height}"
        )
    if frame.image_bgr.shape != (expected_height, expected_width, 3):
        return (
            f"sequence={frame_number}: ndarray shape {frame.image_bgr.shape} "
            f"!= ({expected_height}, {expected_width}, 3)"
        )
    if frame.wgc_timespan != frame_number * 100_000:
        return (
            f"sequence={frame_number}: wgc_timespan={frame.wgc_timespan} "
            f"!= {frame_number * 100_000}"
        )

    for role, row_index in ((1, 0), (2, expected_height // 2), (3, expected_height - 1)):
        row = frame.image_bgr[row_index]
        flat_row = row.reshape(-1)
        start_tag = int.from_bytes(flat_row[:4].tobytes(), "little")
        end_tag = int.from_bytes(flat_row[-4:].tobytes(), "little")
        if start_tag != frame_number or end_tag != frame_number:
            return (
                f"sequence={frame_number} row={row_index}: tag mismatch "
                f"start={start_tag}, end={end_tag}"
            )

        blue, green, red = _bgr_for(frame_number, salt=role)
        interior = row[2:-2]  # avoids 4-byte tags at bytes [0:4] and [-4:]
        if not (
            np.all(interior[:, 0] == blue)
            and np.all(interior[:, 1] == green)
            and np.all(interior[:, 2] == red)
        ):
            return f"sequence={frame_number} row={row_index}: pixel signature mismatch"

    return None


def _spawn_writer_worker(
    shared_memory_name: str,
    max_side: int,
    slots: int,
    frame_total: int,
    ready_event: Any,
    done_event: Any,
) -> None:
    """Spawned child worker that writes ``frame_total`` synthetic frames at full speed."""
    with SharedFrameBuffer.attach(
        shared_memory_name, max_side=max_side, slots=slots
    ) as frame_buffer:
        ready_event.set()
        for frame_number in range(1, frame_total + 1):
            width, height = STRESS_RESOLUTIONS[
                (frame_number - 1) % len(STRESS_RESOLUTIONS)
            ]
            image = _make_marked_frame(frame_number, width, height)
            written_sequence = frame_buffer.write(
                image,
                captured_at=time.monotonic(),
                wgc_timespan=frame_number * 100_000,
            )
            if written_sequence != frame_number:
                raise AssertionError(
                    f"Expected written sequence {frame_number}, got {written_sequence}"
                )
        done_event.set()


class TestScaledSize(unittest.TestCase):
    """Verify ``scaled_size`` clamping on extreme and standard aspect ratios."""

    def test_extreme_and_standard_ratios(self) -> None:
        self.assertEqual(scaled_size(3000, 1, 1280), (1280, 1))
        self.assertEqual(scaled_size(1, 3000, 1280), (1, 1280))
        self.assertEqual(scaled_size(3840, 2160, 1280), (1280, 720))
        self.assertEqual(scaled_size(2560, 1440, 1280), (1280, 720))
        self.assertEqual(scaled_size(1920, 1080, 1280), (1280, 720))
        self.assertEqual(scaled_size(640, 360, 1280), (640, 360))
        self.assertEqual(scaled_size(1280, 1280, 1280), (1280, 1280))

        for invalid_dimensions in (
            (0, 100, 1280),
            (100, 0, 1280),
            (-10, 100, 1280),
            (100, 100, 0),
        ):
            with self.assertRaises(ValueError):
                scaled_size(*invalid_dimensions)


class TestSharedFrameBuffer(unittest.TestCase):
    """Unit and cross-process stress tests for ``SharedFrameBuffer``."""

    def test_1_basic_read_write_and_caller_owned_copy(self) -> None:
        """Empty buffer returns None; sequence increments; mutating copy does not alter shared memory."""
        with SharedFrameBuffer.create(max_side=256, slots=3) as frame_buffer:
            self.assertIsNone(frame_buffer.read_latest())

            for expected_sequence in range(1, 4):
                width = 64 + expected_sequence * 8
                height = 48 + expected_sequence * 4
                source_image = np.full(
                    (height, width, 3),
                    [
                        10 * expected_sequence,
                        20 * expected_sequence,
                        30 * expected_sequence,
                    ],
                    dtype=np.uint8,
                )
                source_image[0, 0] = [expected_sequence, 255 - expected_sequence, 99]
                timestamp = 100.25 + expected_sequence
                wgc_timespan = expected_sequence * 123_456

                written_sequence = frame_buffer.write(
                    source_image, captured_at=timestamp, wgc_timespan=wgc_timespan
                )
                self.assertEqual(written_sequence, expected_sequence)

                frame = frame_buffer.read_latest()
                self.assertIsNotNone(frame)
                assert frame is not None
                self.assertEqual(frame.sequence, expected_sequence)
                self.assertEqual(frame.width, width)
                self.assertEqual(frame.height, height)
                self.assertAlmostEqual(frame.captured_at, timestamp, places=9)
                self.assertEqual(frame.wgc_timespan, wgc_timespan)
                self.assertTrue(np.array_equal(frame.image_bgr, source_image))

            # Mutating the returned array must NOT affect the bytes stored in shared memory.
            first_copy = frame_buffer.read_latest()
            assert first_copy is not None
            original_snapshot = first_copy.image_bgr.copy()
            first_copy.image_bgr[:] = 0

            second_copy = frame_buffer.read_latest()
            assert second_copy is not None
            self.assertTrue(np.array_equal(second_copy.image_bgr, original_snapshot))

    def test_2a_multi_resolution_and_dynamic_resize(self) -> None:
        """Simulate diverse monitors/aspect ratios via scaled_size on one buffer."""
        source_resolutions = [
            (3840, 2160),  # 4K
            (2560, 1440),  # 2K
            (1920, 1080),  # 1080p
            (3440, 1440),  # 21:9 ultrawide
            (5120, 1440),  # 32:9 super-ultrawide
            (1080, 1920),  # portrait
            (640, 360),    # small window (not enlarged)
            (1279, 719),   # DPI odd dimensions
            (3000, 1),     # extreme flat window -> clamped to 1280x1
            (1, 3000),     # extreme tall window -> clamped to 1x1280
            (1280, 1280),  # full-capacity square
        ]

        with SharedFrameBuffer.create(max_side=1280, slots=3) as frame_buffer:
            for index, (raw_width, raw_height) in enumerate(
                source_resolutions, start=1
            ):
                width, height = scaled_size(raw_width, raw_height, 1280)
                self.assertGreaterEqual(width, 1)
                self.assertGreaterEqual(height, 1)
                self.assertLessEqual(width, 1280)
                self.assertLessEqual(height, 1280)

                blue, green, red = _bgr_for(index, salt=7)
                image = np.empty((height, width, 3), dtype=np.uint8)
                image[:, :, 0] = blue
                image[:, :, 1] = green
                image[:, :, 2] = red
                image[0, 0] = [index & 0xFF, (index * 3) & 0xFF, (index * 7) & 0xFF]
                image[-1, -1] = [(255 - index) & 0xFF, 42, 84]

                written_sequence = frame_buffer.write(
                    image, captured_at=float(index), wgc_timespan=index * 1000
                )
                self.assertEqual(written_sequence, index)

                captured = frame_buffer.read_latest()
                assert captured is not None
                self.assertEqual(
                    (captured.width, captured.height, captured.sequence),
                    (width, height, index),
                )
                self.assertEqual(captured.image_bgr.shape, (height, width, 3))
                self.assertTrue(np.array_equal(captured.image_bgr, image))

    def test_2b_slot_wraparound_large_to_small_no_stale_data(self) -> None:
        """Overwriting slot 0 with 320x240 after 1280x1280 leaves zero stale pixels."""
        with SharedFrameBuffer.create(max_side=1280, slots=3) as frame_buffer:
            # Slot 0: maximum-capacity 1280x1280 filled with 0xAA.
            large_frame = np.full((1280, 1280, 3), 0xAA, dtype=np.uint8)
            self.assertEqual(frame_buffer.write(large_frame, 1.0, 10), 1)

            # Slot 1 and Slot 2: advance ring buffer so next write wraps to Slot 0.
            self.assertEqual(
                frame_buffer.write(
                    np.full((480, 640, 3), 0xBB, dtype=np.uint8), 2.0, 20
                ),
                2,
            )
            self.assertEqual(
                frame_buffer.write(
                    np.full((480, 640, 3), 0xCC, dtype=np.uint8), 3.0, 30
                ),
                3,
            )

            # Slot 0 again: much smaller 320x240 frame with distinct channel values.
            small_frame = np.empty((240, 320, 3), dtype=np.uint8)
            small_frame[:, :, 0] = 11
            small_frame[:, :, 1] = 22
            small_frame[:, :, 2] = 33
            self.assertEqual(frame_buffer.write(small_frame, 4.0, 40), 4)

            captured = frame_buffer.read_latest()
            assert captured is not None
            self.assertEqual(captured.sequence, 4)
            self.assertEqual((captured.width, captured.height), (320, 240))
            self.assertEqual(captured.image_bgr.shape, (240, 320, 3))
            self.assertEqual(captured.image_bgr.nbytes, 320 * 240 * 3)
            self.assertTrue(np.array_equal(captured.image_bgr, small_frame))
            self.assertFalse(np.any(captured.image_bgr == 0xAA))

    def test_2c_odd_max_side_16_byte_alignment(self) -> None:
        """Odd max_side=1001 keeps every slot 16-byte aligned and reads/writes cleanly."""
        with SharedFrameBuffer.create(max_side=1001, slots=3) as frame_buffer:
            self.assertEqual(frame_buffer.slot_stride % 16, 0)
            for slot_index in range(frame_buffer.slots):
                self.assertEqual(frame_buffer._slot_offset(slot_index) % 16, 0)

            test_shapes = [(1001, 1001), (503, 1001), (1001, 503), (1, 1001)]
            for index, (height, width) in enumerate(test_shapes, start=1):
                image = np.full((height, width, 3), index * 31, dtype=np.uint8)
                image[0, 0] = [1, 2, index]
                image[-1, -1] = [index, 4, 5]
                self.assertEqual(
                    frame_buffer.write(image, float(index), index * 500), index
                )
                captured = frame_buffer.read_latest()
                assert captured is not None
                self.assertEqual(
                    (captured.width, captured.height, captured.sequence),
                    (width, height, index),
                )
                self.assertTrue(np.array_equal(captured.image_bgr, image))

    def test_3_non_contiguous_bgra_slice_and_row_stride_padding(self) -> None:
        """Non-contiguous BGRA[:, :, :3] and row-stride-padded views round-trip identically."""
        with SharedFrameBuffer.create(max_side=512, slots=3) as frame_buffer:
            # Case A: 4-channel BGRA sliced to 3-channel BGR (non-contiguous on axis 2).
            height, width = 180, 320
            random_generator = np.random.default_rng(42)
            bgra_image = random_generator.integers(
                0, 256, size=(height, width, 4), dtype=np.uint8
            )
            bgr_slice = bgra_image[:, :, :3]
            self.assertFalse(bgr_slice.flags["C_CONTIGUOUS"])

            self.assertEqual(frame_buffer.write(bgr_slice, 1.0, 100), 1)
            captured_a = frame_buffer.read_latest()
            assert captured_a is not None
            self.assertTrue(captured_a.image_bgr.flags["C_CONTIGUOUS"])
            self.assertTrue(np.array_equal(captured_a.image_bgr, bgr_slice))

            # Case B: 3-channel array with trailing row-stride padding (garbage 0xEE in pad).
            height_2, width_2 = 123, 211
            row_pitch_3 = width_2 * 3 + 48
            raw_bgr = np.full((height_2, row_pitch_3), 0xEE, dtype=np.uint8)
            expected_bgr = random_generator.integers(
                0, 250, size=(height_2, width_2, 3), dtype=np.uint8
            )
            raw_bgr[:, : width_2 * 3] = expected_bgr.reshape(height_2, width_2 * 3)
            padded_bgr = raw_bgr[:, : width_2 * 3].reshape(height_2, width_2, 3)
            self.assertFalse(padded_bgr.flags["C_CONTIGUOUS"])

            self.assertEqual(frame_buffer.write(padded_bgr, 2.0, 200), 2)
            captured_b = frame_buffer.read_latest()
            assert captured_b is not None
            self.assertTrue(np.array_equal(captured_b.image_bgr, expected_bgr))

            # Case C: Mimics Windows Graphics Capture NativeMappedFrame (BGRA + row pitch).
            row_pitch_4 = width_2 * 4 + 64
            raw_bgra = np.full((height_2, row_pitch_4), 0xDD, dtype=np.uint8)
            source_bgra = random_generator.integers(
                0, 250, size=(height_2, width_2, 4), dtype=np.uint8
            )
            raw_bgra[:, : width_2 * 4] = source_bgra.reshape(height_2, width_2 * 4)
            wgc_like_bgr = raw_bgra[:, : width_2 * 4].reshape(height_2, width_2, 4)[
                :, :, :3
            ]
            self.assertFalse(wgc_like_bgr.flags["C_CONTIGUOUS"])

            self.assertEqual(frame_buffer.write(wgc_like_bgr, 3.0, 300), 3)
            captured_c = frame_buffer.read_latest()
            assert captured_c is not None
            self.assertTrue(np.array_equal(captured_c.image_bgr, source_bgra[:, :, :3]))

    def test_4_validation_errors_and_lifecycle(self) -> None:
        """Invalid inputs, attach mismatches, idempotent cleanup, and post-close guards."""
        for bad_kwargs in (
            {"max_side": 128, "slots": 1},
            {"max_side": 128, "slots": 0},
            {"max_side": 0, "slots": 3},
            {"max_side": -1, "slots": 3},
        ):
            with self.assertRaises(ValueError):
                SharedFrameBuffer.create(**bad_kwargs)

        with self.assertRaises(ValueError):
            SharedFrameBuffer.attach("")
        with self.assertRaises(CaptureError):
            SharedFrameBuffer.attach("nonexistent_gameassistance_shared_memory_segment")

        kept_frame: CapturedFrame | None = None
        with SharedFrameBuffer.create(max_side=128, slots=3) as parent_buffer:
            with self.assertRaises(CaptureError):
                SharedFrameBuffer.attach(parent_buffer.name, max_side=256, slots=3)

            valid_image = np.full((32, 48, 3), 77, dtype=np.uint8)
            self.assertEqual(parent_buffer.write(valid_image, 1.0, 10), 1)

            invalid_arrays = [
                np.zeros((32, 129, 3), dtype=np.uint8),   # width > max_side
                np.zeros((129, 32, 3), dtype=np.uint8),   # height > max_side
                np.zeros((32, 32, 4), dtype=np.uint8),    # 4 channels
                np.zeros((32, 32, 3), dtype=np.float32),  # float32
                np.zeros((0, 0, 3), dtype=np.uint8),      # 0x0
                np.zeros((32, 32), dtype=np.uint8),       # 2D
            ]
            for invalid_array in invalid_arrays:
                with self.assertRaises(ValueError):
                    parent_buffer.write(invalid_array, 2.0, 20)

            with self.assertRaises(ValueError):
                parent_buffer.read_latest(max_retries=0)

            # Buffer state & sequence counter remain intact after rejected writes.
            with SharedFrameBuffer.attach(
                parent_buffer.name, max_side=128, slots=3
            ) as attached_buffer:
                kept_frame = attached_buffer.read_latest()
                assert kept_frame is not None
                self.assertEqual(kept_frame.sequence, 1)
                self.assertTrue(np.array_equal(kept_frame.image_bgr, valid_image))

                next_frame = np.full((16, 16, 3), 88, dtype=np.uint8)
                self.assertEqual(parent_buffer.write(next_frame, 3.0, 30), 2)
                kept_frame = attached_buffer.read_latest()
                assert kept_frame is not None
                self.assertEqual(kept_frame.sequence, 2)

            self.assertTrue(attached_buffer.is_closed)
            attached_buffer.close()

        self.assertTrue(parent_buffer.is_closed)
        assert kept_frame is not None
        self.assertEqual(int(kept_frame.image_bgr[0, 0, 0]), 88)

        parent_buffer.close()
        parent_buffer.unlink()
        parent_buffer.unlink()

        with self.assertRaises(CaptureError):
            parent_buffer.read_latest()
        with self.assertRaises(CaptureError):
            parent_buffer.write(np.zeros((8, 8, 3), dtype=np.uint8), 4.0, 40)
        with self.assertRaises(CaptureError):
            with parent_buffer:
                pass

    def test_5_cross_process_spawn_seqlock_stress(self) -> None:
        """Windows spawn child writes 300 multi-res frames; parent asserts 0 torn frames."""
        frame_total = 300
        process_context = multiprocessing.get_context("spawn")
        ready_event = process_context.Event()
        done_event = process_context.Event()

        torn_errors: list[str] = []
        latencies_ms: list[float] = []
        seen_sequences: set[int] = set()
        seen_resolutions: set[tuple[int, int]] = set()
        previous_sequence = 0
        retry_exhausted_none = 0

        with SharedFrameBuffer.create(max_side=1280, slots=3) as frame_buffer:
            writer_process = process_context.Process(
                target=_spawn_writer_worker,
                args=(
                    frame_buffer.name,
                    1280,
                    3,
                    frame_total,
                    ready_event,
                    done_event,
                ),
            )
            writer_process.start()
            try:
                self.assertTrue(
                    ready_event.wait(timeout=15.0),
                    "Spawned writer process did not signal ready in time.",
                )

                started_at = time.perf_counter()
                while not done_event.is_set():
                    read_started_at = time.perf_counter()
                    frame = frame_buffer.read_latest()
                    read_elapsed_ms = (time.perf_counter() - read_started_at) * 1000.0
                    if frame is None:
                        if previous_sequence > 0:
                            retry_exhausted_none += 1
                        continue

                    latencies_ms.append(read_elapsed_ms)
                    if frame.sequence < previous_sequence:
                        torn_errors.append(
                            f"sequence decreased: {frame.sequence} < {previous_sequence}"
                        )
                    previous_sequence = frame.sequence
                    seen_sequences.add(frame.sequence)
                    seen_resolutions.add((frame.width, frame.height))

                    verification_error = _verify_marked_frame(frame)
                    if verification_error is not None:
                        torn_errors.append(verification_error)

                read_started_at = time.perf_counter()
                final_frame = frame_buffer.read_latest()
                read_elapsed_ms = (time.perf_counter() - read_started_at) * 1000.0
                elapsed_seconds = time.perf_counter() - started_at

                writer_process.join(timeout=15.0)
                self.assertEqual(writer_process.exitcode, 0)
            finally:
                if writer_process.is_alive():
                    writer_process.terminate()
                    writer_process.join(timeout=5.0)

            self.assertIsNotNone(final_frame)
            assert final_frame is not None
            latencies_ms.append(read_elapsed_ms)
            self.assertEqual(final_frame.sequence, frame_total)
            self.assertGreaterEqual(final_frame.sequence, previous_sequence)
            seen_sequences.add(final_frame.sequence)
            seen_resolutions.add((final_frame.width, final_frame.height))
            final_error = _verify_marked_frame(final_frame)
            if final_error is not None:
                torn_errors.append(final_error)

        self.assertEqual(
            torn_errors, [], f"Torn/corrupt frames detected: {torn_errors[:5]}"
        )
        self.assertGreater(len(latencies_ms), 0)
        self.assertGreaterEqual(len(seen_resolutions), 2)

        sorted_latencies = sorted(latencies_ms)
        mean_ms = statistics.fmean(sorted_latencies)
        p50_ms = statistics.median(sorted_latencies)
        p95_ms = sorted_latencies[
            min(len(sorted_latencies) - 1, int(len(sorted_latencies) * 0.95))
        ]
        max_ms = sorted_latencies[-1]
        write_hz = frame_total / elapsed_seconds if elapsed_seconds > 0 else 0.0

        print(
            f"\n[Seqlock spawn stress] frames={frame_total} ({write_hz:.1f} Hz, "
            f"{elapsed_seconds:.2f}s) | valid_reads={len(latencies_ms)} "
            f"(unique_sequence={len(seen_sequences)}, "
            f"retry_exhausted_none={retry_exhausted_none}) | torn=0 | "
            f"resolutions={len(seen_resolutions)}/{len(STRESS_RESOLUTIONS)} | "
            f"read_latest mean={mean_ms:.3f} ms, p50={p50_ms:.3f} ms, "
            f"p95={p95_ms:.3f} ms, max={max_ms:.3f} ms",
            flush=True,
        )

    def test_6_real_capture_smoke(self) -> None:
        """Smoke-test scaling and shared-memory round-trip using newest local PNG if available."""
        capture_path = newest_capture()
        if capture_path is None:
            self.skipTest("No PNG capture found in backend/captures/.")

        image = cv2.imread(str(capture_path), cv2.IMREAD_UNCHANGED)
        self.assertIsNotNone(image, "Could not decode newest capture PNG.")
        assert image is not None

        if image.ndim == 3 and image.shape[2] == 4:
            bgr_image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
        elif image.ndim == 3 and image.shape[2] == 3:
            bgr_image = image
        else:
            self.fail(f"Unexpected PNG array shape: {image.shape}")

        height, width = bgr_image.shape[:2]
        new_width, new_height = scaled_size(width, height, 1280)
        if (new_width, new_height) != (width, height):
            bgr_image = cv2.resize(
                bgr_image, (new_width, new_height), interpolation=cv2.INTER_AREA
            )

        with SharedFrameBuffer.create(max_side=1280, slots=3) as frame_buffer:
            sequence = frame_buffer.write(
                bgr_image, captured_at=time.monotonic(), wgc_timespan=1
            )
            self.assertEqual(sequence, 1)
            captured = frame_buffer.read_latest()
            assert captured is not None
            self.assertEqual(
                (captured.width, captured.height, captured.sequence),
                (new_width, new_height, 1),
            )
            self.assertTrue(np.array_equal(captured.image_bgr, bgr_image))


def _make_encoded_frame(
    captured_at: float,
    payload_size: int = 128,
    *,
    wgc_timespan: int = 0,
    width: int = 1280,
    height: int = 720,
) -> EncodedFrame:
    """Build a synthetic ``EncodedFrame`` with deterministic byte size."""
    marker = (
        bytes([int(captured_at * 10) & 0xFF])
        if math.isfinite(captured_at)
        else b"\x00"
    )
    return EncodedFrame(
        jpeg_bytes=marker * payload_size,
        width=width,
        height=height,
        captured_at=captured_at,
        wgc_timespan=wgc_timespan,
    )


def _make_real_jpeg_frame(
    captured_at: float,
    *,
    width: int = 320,
    height: int = 180,
    color_bgr: tuple[int, int, int] = (40, 120, 200),
    wgc_timespan: int = 0,
) -> EncodedFrame:
    """Build a real decodable JPEG ``EncodedFrame`` for MP4 muxing tests."""
    image = np.full((height, width, 3), color_bgr, dtype=np.uint8)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])
    assert ok
    return EncodedFrame(
        jpeg_bytes=encoded.tobytes(),
        width=width,
        height=height,
        captured_at=captured_at,
        wgc_timespan=wgc_timespan,
    )


class TestVideoRingBuffer(unittest.TestCase):
    """Unit and multithreaded concurrency tests for ``VideoRingBuffer``."""

    def test_1_empty_buffer_behavior(self) -> None:
        """Empty buffer reports zero stats, returns empty slices, and clears safely."""
        video_buffer = VideoRingBuffer()
        self.assertEqual(video_buffer.max_seconds, 15.0)
        self.assertEqual(video_buffer.max_frames, 64)
        self.assertEqual(len(video_buffer), 0)
        self.assertEqual(
            video_buffer.stats(),
            {"frame_count": 0, "duration_seconds": 0.0, "total_bytes": 0},
        )
        self.assertEqual(video_buffer.slice_seconds(5.0), [])
        self.assertEqual(video_buffer.slice_seconds(0.0), [])
        self.assertEqual(video_buffer.slice_seconds(-3.0), [])

        video_buffer.clear()
        self.assertEqual(len(video_buffer), 0)
        self.assertEqual(
            video_buffer.stats(),
            {"frame_count": 0, "duration_seconds": 0.0, "total_bytes": 0},
        )

    def test_2_basic_append_and_exact_stats(self) -> None:
        """Appending frames (including equal timestamps) tracks exact stats & bytes."""
        video_buffer = VideoRingBuffer(max_seconds=20.0, max_frames=16)

        frame_1 = _make_encoded_frame(10.0, payload_size=100, wgc_timespan=1)
        video_buffer.append(frame_1)
        self.assertEqual(len(video_buffer), 1)
        self.assertEqual(
            video_buffer.stats(),
            {"frame_count": 1, "duration_seconds": 0.0, "total_bytes": 100},
        )

        frame_2 = _make_encoded_frame(10.0, payload_size=250, wgc_timespan=2)
        frame_3 = _make_encoded_frame(12.5, payload_size=375, wgc_timespan=3)
        video_buffer.append(frame_2)
        video_buffer.append(frame_3)

        self.assertEqual(len(video_buffer), 3)
        buffer_stats = video_buffer.stats()
        self.assertEqual(buffer_stats["frame_count"], 3)
        self.assertAlmostEqual(buffer_stats["duration_seconds"], 2.5, places=9)
        self.assertEqual(buffer_stats["total_bytes"], 100 + 250 + 375)

        all_frames = video_buffer.slice_seconds(100.0)
        self.assertEqual(all_frames, [frame_1, frame_2, frame_3])
        self.assertEqual(
            buffer_stats["total_bytes"],
            sum(len(frame.jpeg_bytes) for frame in all_frames),
        )

        video_buffer.clear()
        self.assertEqual(len(video_buffer), 0)
        self.assertEqual(
            video_buffer.stats(),
            {"frame_count": 0, "duration_seconds": 0.0, "total_bytes": 0},
        )

    def test_3_time_window_eviction(self) -> None:
        """Exact max_seconds boundary is kept; older frames evict; >=1 frame always kept."""
        video_buffer = VideoRingBuffer(max_seconds=10.0, max_frames=64)

        frame_1 = _make_encoded_frame(100.0, payload_size=111)
        frame_2 = _make_encoded_frame(105.0, payload_size=222)
        frame_3 = _make_encoded_frame(110.0, payload_size=333)
        video_buffer.append(frame_1)
        video_buffer.append(frame_2)
        video_buffer.append(frame_3)

        self.assertEqual(len(video_buffer), 3)
        self.assertEqual(video_buffer.slice_seconds(100.0), [frame_1, frame_2, frame_3])
        self.assertEqual(
            video_buffer.stats(),
            {"frame_count": 3, "duration_seconds": 10.0, "total_bytes": 666},
        )

        frame_4 = _make_encoded_frame(110.5, payload_size=444)
        video_buffer.append(frame_4)
        self.assertEqual(len(video_buffer), 3)
        self.assertEqual(video_buffer.slice_seconds(100.0), [frame_2, frame_3, frame_4])
        buffer_stats = video_buffer.stats()
        self.assertEqual(buffer_stats["frame_count"], 3)
        self.assertAlmostEqual(buffer_stats["duration_seconds"], 5.5, places=9)
        self.assertEqual(buffer_stats["total_bytes"], 222 + 333 + 444)

        frame_5 = _make_encoded_frame(500.0, payload_size=77)
        video_buffer.append(frame_5)
        self.assertEqual(len(video_buffer), 1)
        self.assertEqual(video_buffer.slice_seconds(1.0), [frame_5])
        self.assertEqual(
            video_buffer.stats(),
            {"frame_count": 1, "duration_seconds": 0.0, "total_bytes": 77},
        )

    def test_4_max_frames_hard_cap(self) -> None:
        """Rapidly appending beyond max_frames caps frame count and keeps exact bytes."""
        video_buffer = VideoRingBuffer(max_seconds=60.0, max_frames=5)
        pushed_frames: list[EncodedFrame] = []

        for index in range(20):
            frame = _make_encoded_frame(
                10.0 + index * 0.01,
                payload_size=50 + index * 10,
                wgc_timespan=index,
            )
            video_buffer.append(frame)
            pushed_frames.append(frame)
            self.assertLessEqual(len(video_buffer), 5)

        remaining_frames = video_buffer.slice_seconds(100.0)
        expected_frames = pushed_frames[-5:]
        self.assertEqual(len(video_buffer), 5)
        self.assertEqual(remaining_frames, expected_frames)
        self.assertEqual(
            video_buffer.stats()["total_bytes"],
            sum(len(frame.jpeg_bytes) for frame in expected_frames),
        )

        single_frame_buffer = VideoRingBuffer(max_seconds=60.0, max_frames=1)
        for index in range(5):
            frame = _make_encoded_frame(1.0 + index, payload_size=30 + index)
            single_frame_buffer.append(frame)
            self.assertEqual(len(single_frame_buffer), 1)
            self.assertEqual(
                single_frame_buffer.stats(),
                {
                    "frame_count": 1,
                    "duration_seconds": 0.0,
                    "total_bytes": 30 + index,
                },
            )

    def test_5_slice_seconds_behavior_and_static_screen_anchor(self) -> None:
        """slice_seconds handles <=0, partial/full windows, and tail-frame anchoring."""
        video_buffer = VideoRingBuffer(max_seconds=30.0, max_frames=32)
        frames = [
            _make_encoded_frame(timestamp, payload_size=100 + index, wgc_timespan=index)
            for index, timestamp in enumerate((10.0, 12.0, 14.0, 16.0, 18.0))
        ]
        for frame in frames:
            video_buffer.append(frame)

        self.assertEqual(video_buffer.slice_seconds(0.0), [])
        self.assertEqual(video_buffer.slice_seconds(-5.0), [])

        partial_slice = video_buffer.slice_seconds(4.0)
        self.assertEqual(partial_slice, frames[2:])

        partial_slice.clear()
        self.assertEqual(len(video_buffer), 5)

        self.assertEqual(video_buffer.slice_seconds(999.0), frames)
        self.assertEqual(video_buffer.slice_seconds(float("inf")), frames)

        static_buffer = VideoRingBuffer(max_seconds=15.0, max_frames=32)
        stale_anchor = time.monotonic() - 120.0
        stale_frames = [
            _make_encoded_frame(stale_anchor + offset, payload_size=64)
            for offset in (0.0, 2.0, 4.0)
        ]
        for frame in stale_frames:
            static_buffer.append(frame)

        self.assertEqual(static_buffer.slice_seconds(2.5), stale_frames[1:])
        self.assertEqual(static_buffer.slice_seconds(10.0), stale_frames)

    def test_6_validation_and_export_mp4_errors(self) -> None:
        """Invalid config/timestamps/NaN raise ValueError; empty or corrupt export_mp4 raises CaptureError."""
        for bad_seconds in (0.0, -1.0, float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                VideoRingBuffer(max_seconds=bad_seconds)

        for bad_frames in (0, -1, -100):
            with self.assertRaises(ValueError):
                VideoRingBuffer(max_frames=bad_frames)

        video_buffer = VideoRingBuffer(max_seconds=10.0, max_frames=10)
        with self.assertRaises(CaptureError):
            video_buffer.export_mp4(5.0)

        for bad_timestamp in (float("nan"), float("inf"), float("-inf")):
            bad_frame = _make_encoded_frame(bad_timestamp)
            with self.assertRaises(ValueError):
                video_buffer.append(bad_frame)

        valid_frame = _make_encoded_frame(50.0, payload_size=200)
        video_buffer.append(valid_frame)

        backwards_frame = _make_encoded_frame(49.999, payload_size=99)
        with self.assertRaises(ValueError):
            video_buffer.append(backwards_frame)
        self.assertEqual(len(video_buffer), 1)
        self.assertEqual(video_buffer.stats()["total_bytes"], 200)

        with self.assertRaises(ValueError):
            video_buffer.slice_seconds(float("nan"))
        with self.assertRaises(ValueError):
            video_buffer.export_mp4(float("nan"))
        with self.assertRaises(CaptureError):
            video_buffer.export_mp4(0.0)
        # Synthetic non-JPEG bytes must fail cleanly with CaptureError.
        with self.assertRaises(CaptureError):
            video_buffer.export_mp4(5.0)

    def test_7_multithreaded_concurrent_append_and_reads(self) -> None:
        """High-rate writer thread + concurrent reader threads stay consistent and error-free."""
        video_buffer = VideoRingBuffer(max_seconds=5.0, max_frames=32)
        total_writes = 1000
        stop_event = threading.Event()
        errors: list[BaseException] = []
        read_counts = [0, 0, 0, 0]

        def writer() -> None:
            try:
                for index in range(1, total_writes + 1):
                    frame = _make_encoded_frame(
                        captured_at=100.0 + index * 0.02,
                        payload_size=100 + (index % 300),
                        wgc_timespan=index,
                    )
                    video_buffer.append(frame)
            except BaseException as error:  # pragma: no cover - surfaced via assertion
                errors.append(error)
            finally:
                stop_event.set()

        def reader(worker_index: int) -> None:
            try:
                window_seconds = 1.0 + worker_index * 1.5
                while not stop_event.is_set() or read_counts[worker_index] == 0:
                    sliced_frames = video_buffer.slice_seconds(window_seconds)
                    if len(sliced_frames) > video_buffer.max_frames:
                        raise AssertionError(
                            f"Slice exceeded max_frames: {len(sliced_frames)} > {video_buffer.max_frames}"
                        )
                    for position in range(1, len(sliced_frames)):
                        if (
                            sliced_frames[position].captured_at
                            < sliced_frames[position - 1].captured_at
                        ):
                            raise AssertionError(
                                "Non-monotonic timestamps in slice: "
                                f"{sliced_frames[position].captured_at} < "
                                f"{sliced_frames[position - 1].captured_at}"
                            )

                    buffer_stats = video_buffer.stats()
                    if buffer_stats["frame_count"] > video_buffer.max_frames:
                        raise AssertionError(f"Stats frame_count overflow: {buffer_stats}")
                    if (
                        buffer_stats["total_bytes"] < 0
                        or buffer_stats["duration_seconds"] < 0.0
                    ):
                        raise AssertionError(f"Negative stats value: {buffer_stats}")
                    if (
                        buffer_stats["frame_count"] < 2
                        and buffer_stats["duration_seconds"] != 0.0
                    ):
                        raise AssertionError(
                            f"Non-zero duration for <2 frames: {buffer_stats}"
                        )

                    read_counts[worker_index] += 1
            except BaseException as error:  # pragma: no cover - surfaced via assertion
                errors.append(error)

        writer_thread = threading.Thread(target=writer, name="video-writer")
        reader_threads = [
            threading.Thread(
                target=reader, args=(index,), name=f"video-reader-{index}"
            )
            for index in range(len(read_counts))
        ]

        for reader_thread in reader_threads:
            reader_thread.start()
        writer_thread.start()

        writer_thread.join(timeout=15.0)
        for reader_thread in reader_threads:
            reader_thread.join(timeout=15.0)

        self.assertFalse(writer_thread.is_alive())
        for reader_thread in reader_threads:
            self.assertFalse(reader_thread.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(all(count > 0 for count in read_counts))

        remaining_frames = video_buffer.slice_seconds(float("inf"))
        final_stats = video_buffer.stats()
        self.assertEqual(final_stats["frame_count"], len(remaining_frames))
        self.assertEqual(len(video_buffer), len(remaining_frames))
        self.assertLessEqual(len(remaining_frames), video_buffer.max_frames)
        self.assertEqual(
            final_stats["total_bytes"],
            sum(len(frame.jpeg_bytes) for frame in remaining_frames),
        )
        self.assertEqual(remaining_frames[-1].wgc_timespan, total_writes)

    def test_8_export_mp4_vfr_odd_and_mixed_resolutions(self) -> None:
        """export_mp4 produces valid H.264 MP4 preserving VFR PTS, odd sizes, and resizes."""
        # Case A: Variable-frame-rate timestamps round-trip accurately.
        video_buffer = VideoRingBuffer(max_seconds=15.0, max_frames=32)
        timestamps = [100.0, 100.5, 101.25, 102.0]
        for index, timestamp in enumerate(timestamps):
            video_buffer.append(
                _make_real_jpeg_frame(
                    timestamp,
                    width=320,
                    height=180,
                    color_bgr=(index * 50, 100, 200 - index * 40),
                )
            )

        clip = video_buffer.export_mp4(5.0)
        self.assertIsInstance(clip, ClipResult)
        self.assertEqual(clip.mp4_bytes[4:8], b"ftyp")
        self.assertEqual(clip.frame_count, 4)
        self.assertEqual((clip.width, clip.height), (320, 180))
        self.assertAlmostEqual(clip.duration_seconds, 2.0, places=3)

        with av.open(io.BytesIO(clip.mp4_bytes), format="mp4") as container:
            decoded_frames = list(container.decode(video=0))
            self.assertEqual(len(decoded_frames), 4)
            decoded_times = [round(float(frame.time), 3) for frame in decoded_frames]
            self.assertEqual(decoded_times, [0.0, 0.5, 1.25, 2.0])
            self.assertEqual(
                (decoded_frames[0].width, decoded_frames[0].height), (320, 180)
            )

        # Case B: Odd DPI dimensions (319x179) are padded to even (320x180).
        odd_buffer = VideoRingBuffer(max_seconds=15.0, max_frames=16)
        odd_buffer.append(_make_real_jpeg_frame(10.0, width=319, height=179))
        odd_buffer.append(_make_real_jpeg_frame(10.5, width=319, height=179))
        odd_clip = odd_buffer.export_mp4(5.0)
        self.assertEqual((odd_clip.width, odd_clip.height), (320, 180))
        with av.open(io.BytesIO(odd_clip.mp4_bytes), format="mp4") as container:
            decoded_odd = list(container.decode(video=0))
            self.assertEqual(len(decoded_odd), 2)
            self.assertEqual((decoded_odd[0].width, decoded_odd[0].height), (320, 180))

        # Case C: Mixed resolutions mid-clip normalize to the newest frame's even size.
        mixed_buffer = VideoRingBuffer(max_seconds=15.0, max_frames=16)
        mixed_buffer.append(_make_real_jpeg_frame(20.0, width=640, height=360))
        mixed_buffer.append(_make_real_jpeg_frame(20.5, width=320, height=180))
        mixed_clip = mixed_buffer.export_mp4(5.0)
        self.assertEqual((mixed_clip.width, mixed_clip.height), (320, 180))
        with av.open(io.BytesIO(mixed_clip.mp4_bytes), format="mp4") as container:
            self.assertEqual(len(list(container.decode(video=0))), 2)

        # Case D: Single frame and duplicate timestamps produce valid monotonic MP4s.
        single_buffer = VideoRingBuffer(max_seconds=15.0, max_frames=16)
        single_buffer.append(_make_real_jpeg_frame(30.0))
        single_clip = single_buffer.export_mp4(5.0)
        self.assertEqual(single_clip.frame_count, 1)
        with av.open(io.BytesIO(single_clip.mp4_bytes), format="mp4") as container:
            self.assertEqual(len(list(container.decode(video=0))), 1)

        single_buffer.append(_make_real_jpeg_frame(30.0))
        dup_clip = single_buffer.export_mp4(5.0)
        self.assertEqual(dup_clip.frame_count, 2)
        with av.open(io.BytesIO(dup_clip.mp4_bytes), format="mp4") as container:
            decoded_dup = list(container.decode(video=0))
            self.assertEqual(len(decoded_dup), 2)
            self.assertGreater(decoded_dup[1].pts, decoded_dup[0].pts)


if __name__ == "__main__":
    unittest.main()
