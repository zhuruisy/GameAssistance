"""Unit and concurrency tests for SharedFrameBuffer, VideoRingBuffer, and scaled_size."""

from __future__ import annotations

import math
import multiprocessing as mp
import statistics
import threading
import time
import unittest
from typing import Any

import cv2
import numpy as np

from app.capture import (
    CapturedFrame,
    CaptureError,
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


def _bgr_for(frame_id: int, salt: int) -> tuple[int, int, int]:
    """Deterministic BGR color tuple tied to ``(frame_id, salt)``."""
    return (
        (frame_id * 37 + salt * 53 + 5) & 0xFF,
        (frame_id * 73 + salt * 97 + 11) & 0xFF,
        (frame_id * 131 + salt * 17 + 29) & 0xFF,
    )


def _make_marked_frame(frame_id: int, width: int, height: int) -> np.ndarray:
    """Create a BGR frame with frame-bound markers on first, middle, and last rows."""
    base_b, base_g, base_r = _bgr_for(frame_id, salt=0)
    img = np.empty((height, width, 3), dtype=np.uint8)
    img[:, :, 0] = base_b
    img[:, :, 1] = base_g
    img[:, :, 2] = base_r

    tag = np.frombuffer(frame_id.to_bytes(4, "little"), dtype=np.uint8)
    for role, row_idx in ((1, 0), (2, height // 2), (3, height - 1)):
        row = img[row_idx]
        b, g, r = _bgr_for(frame_id, salt=role)
        row[:, 0] = b
        row[:, 1] = g
        row[:, 2] = r
        flat_row = row.reshape(-1)
        flat_row[:4] = tag
        flat_row[-4:] = tag

    return img


def _verify_marked_frame(frame: CapturedFrame) -> str | None:
    """Return an error description if ``frame`` is torn or inconsistent, else None."""
    fid = frame.seq
    expected_w, expected_h = STRESS_RESOLUTIONS[(fid - 1) % len(STRESS_RESOLUTIONS)]
    if (frame.width, frame.height) != (expected_w, expected_h):
        return (
            f"seq={fid}: resolution mismatch "
            f"{frame.width}x{frame.height} != {expected_w}x{expected_h}"
        )
    if frame.image_bgr.shape != (expected_h, expected_w, 3):
        return (
            f"seq={fid}: ndarray shape {frame.image_bgr.shape} "
            f"!= ({expected_h}, {expected_w}, 3)"
        )
    if frame.wgc_timespan != fid * 100_000:
        return f"seq={fid}: wgc_timespan={frame.wgc_timespan} != {fid * 100_000}"

    for role, row_idx in ((1, 0), (2, expected_h // 2), (3, expected_h - 1)):
        row = frame.image_bgr[row_idx]
        flat_row = row.reshape(-1)
        start_tag = int.from_bytes(flat_row[:4].tobytes(), "little")
        end_tag = int.from_bytes(flat_row[-4:].tobytes(), "little")
        if start_tag != fid or end_tag != fid:
            return (
                f"seq={fid} row={row_idx}: tag mismatch "
                f"start={start_tag}, end={end_tag}"
            )

        b, g, r = _bgr_for(fid, salt=role)
        interior = row[2:-2]  # avoids 4-byte tags at bytes [0:4] and [-4:]
        if not (
            np.all(interior[:, 0] == b)
            and np.all(interior[:, 1] == g)
            and np.all(interior[:, 2] == r)
        ):
            return f"seq={fid} row={row_idx}: pixel signature mismatch"

    return None


def _spawn_writer_worker(
    shm_name: str,
    max_side: int,
    slots: int,
    num_frames: int,
    ready_evt: Any,
    done_evt: Any,
) -> None:
    """Spawned child worker that writes ``num_frames`` synthetic frames at full speed."""
    with SharedFrameBuffer.attach(shm_name, max_side=max_side, slots=slots) as buf:
        ready_evt.set()
        for frame_id in range(1, num_frames + 1):
            w, h = STRESS_RESOLUTIONS[(frame_id - 1) % len(STRESS_RESOLUTIONS)]
            img = _make_marked_frame(frame_id, w, h)
            written_seq = buf.write(
                img,
                captured_at=time.monotonic(),
                wgc_timespan=frame_id * 100_000,
            )
            if written_seq != frame_id:
                raise AssertionError(
                    f"Expected written seq {frame_id}, got {written_seq}"
                )
        done_evt.set()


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

        for bad in ((0, 100, 1280), (100, 0, 1280), (-10, 100, 1280), (100, 100, 0)):
            with self.assertRaises(ValueError):
                scaled_size(*bad)


class TestSharedFrameBuffer(unittest.TestCase):
    """Unit and cross-process stress tests for ``SharedFrameBuffer``."""

    def test_1_basic_read_write_and_caller_owned_copy(self) -> None:
        """Empty buffer returns None; seq increments; mutating copy does not alter SHM."""
        with SharedFrameBuffer.create(max_side=256, slots=3) as buf:
            self.assertIsNone(buf.read_latest())

            for expected_seq in range(1, 4):
                w, h = 64 + expected_seq * 8, 48 + expected_seq * 4
                src = np.full(
                    (h, w, 3),
                    [10 * expected_seq, 20 * expected_seq, 30 * expected_seq],
                    dtype=np.uint8,
                )
                src[0, 0] = [expected_seq, 255 - expected_seq, 99]
                ts = 100.25 + expected_seq
                wgc_ts = expected_seq * 123_456

                seq = buf.write(src, captured_at=ts, wgc_timespan=wgc_ts)
                self.assertEqual(seq, expected_seq)

                frame = buf.read_latest()
                self.assertIsNotNone(frame)
                assert frame is not None
                self.assertEqual(frame.seq, expected_seq)
                self.assertEqual(frame.width, w)
                self.assertEqual(frame.height, h)
                self.assertAlmostEqual(frame.captured_at, ts, places=9)
                self.assertEqual(frame.wgc_timespan, wgc_ts)
                self.assertTrue(np.array_equal(frame.image_bgr, src))

            # Mutating the returned array must NOT affect the bytes stored in SHM.
            first_copy = buf.read_latest()
            assert first_copy is not None
            original_snapshot = first_copy.image_bgr.copy()
            first_copy.image_bgr[:] = 0

            second_copy = buf.read_latest()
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

        with SharedFrameBuffer.create(max_side=1280, slots=3) as buf:
            for idx, (raw_w, raw_h) in enumerate(source_resolutions, start=1):
                w, h = scaled_size(raw_w, raw_h, 1280)
                self.assertGreaterEqual(w, 1)
                self.assertGreaterEqual(h, 1)
                self.assertLessEqual(w, 1280)
                self.assertLessEqual(h, 1280)

                b, g, r = _bgr_for(idx, salt=7)
                img = np.empty((h, w, 3), dtype=np.uint8)
                img[:, :, 0] = b
                img[:, :, 1] = g
                img[:, :, 2] = r
                img[0, 0] = [idx & 0xFF, (idx * 3) & 0xFF, (idx * 7) & 0xFF]
                img[-1, -1] = [(255 - idx) & 0xFF, 42, 84]

                seq = buf.write(img, captured_at=float(idx), wgc_timespan=idx * 1000)
                self.assertEqual(seq, idx)

                got = buf.read_latest()
                assert got is not None
                self.assertEqual((got.width, got.height, got.seq), (w, h, idx))
                self.assertEqual(got.image_bgr.shape, (h, w, 3))
                self.assertTrue(np.array_equal(got.image_bgr, img))

    def test_2b_slot_wraparound_large_to_small_no_stale_data(self) -> None:
        """Overwriting slot 0 with 320x240 after 1280x1280 leaves zero stale pixels."""
        with SharedFrameBuffer.create(max_side=1280, slots=3) as buf:
            # Slot 0: maximum-capacity 1280x1280 filled with 0xAA.
            large = np.full((1280, 1280, 3), 0xAA, dtype=np.uint8)
            self.assertEqual(buf.write(large, 1.0, 10), 1)

            # Slot 1 and Slot 2: advance ring buffer so next write wraps to Slot 0.
            self.assertEqual(
                buf.write(np.full((480, 640, 3), 0xBB, dtype=np.uint8), 2.0, 20), 2
            )
            self.assertEqual(
                buf.write(np.full((480, 640, 3), 0xCC, dtype=np.uint8), 3.0, 30), 3
            )

            # Slot 0 again: much smaller 320x240 frame with distinct channel values.
            small = np.empty((240, 320, 3), dtype=np.uint8)
            small[:, :, 0] = 11
            small[:, :, 1] = 22
            small[:, :, 2] = 33
            self.assertEqual(buf.write(small, 4.0, 40), 4)

            got = buf.read_latest()
            assert got is not None
            self.assertEqual(got.seq, 4)
            self.assertEqual((got.width, got.height), (320, 240))
            self.assertEqual(got.image_bgr.shape, (240, 320, 3))
            self.assertEqual(got.image_bgr.nbytes, 320 * 240 * 3)
            self.assertTrue(np.array_equal(got.image_bgr, small))
            self.assertFalse(np.any(got.image_bgr == 0xAA))

    def test_2c_odd_max_side_16_byte_alignment(self) -> None:
        """Odd max_side=1001 keeps every slot 16-byte aligned and reads/writes cleanly."""
        with SharedFrameBuffer.create(max_side=1001, slots=3) as buf:
            self.assertEqual(buf.slot_stride % 16, 0)
            for slot_idx in range(buf.slots):
                self.assertEqual(buf._slot_offset(slot_idx) % 16, 0)

            test_shapes = [(1001, 1001), (503, 1001), (1001, 503), (1, 1001)]
            for idx, (h, w) in enumerate(test_shapes, start=1):
                img = np.full((h, w, 3), idx * 31, dtype=np.uint8)
                img[0, 0] = [1, 2, idx]
                img[-1, -1] = [idx, 4, 5]
                self.assertEqual(buf.write(img, float(idx), idx * 500), idx)
                got = buf.read_latest()
                assert got is not None
                self.assertEqual((got.width, got.height, got.seq), (w, h, idx))
                self.assertTrue(np.array_equal(got.image_bgr, img))

    def test_3_non_contiguous_bgra_slice_and_row_stride_padding(self) -> None:
        """Non-contiguous BGRA[:, :, :3] and row-stride-padded views round-trip identically."""
        with SharedFrameBuffer.create(max_side=512, slots=3) as buf:
            # Case A: 4-channel BGRA sliced to 3-channel BGR (non-contiguous on axis 2).
            h, w = 180, 320
            rng = np.random.default_rng(42)
            bgra = rng.integers(0, 256, size=(h, w, 4), dtype=np.uint8)
            bgr_slice = bgra[:, :, :3]
            self.assertFalse(bgr_slice.flags["C_CONTIGUOUS"])

            self.assertEqual(buf.write(bgr_slice, 1.0, 100), 1)
            got_a = buf.read_latest()
            assert got_a is not None
            self.assertTrue(got_a.image_bgr.flags["C_CONTIGUOUS"])
            self.assertTrue(np.array_equal(got_a.image_bgr, bgr_slice))

            # Case B: 3-channel array with trailing row-stride padding (garbage 0xEE in pad).
            h2, w2 = 123, 211
            row_pitch_3 = w2 * 3 + 48
            raw_bgr = np.full((h2, row_pitch_3), 0xEE, dtype=np.uint8)
            expected_bgr = rng.integers(0, 250, size=(h2, w2, 3), dtype=np.uint8)
            raw_bgr[:, : w2 * 3] = expected_bgr.reshape(h2, w2 * 3)
            padded_bgr = raw_bgr[:, : w2 * 3].reshape(h2, w2, 3)
            self.assertFalse(padded_bgr.flags["C_CONTIGUOUS"])

            self.assertEqual(buf.write(padded_bgr, 2.0, 200), 2)
            got_b = buf.read_latest()
            assert got_b is not None
            self.assertTrue(np.array_equal(got_b.image_bgr, expected_bgr))

            # Case C: Mimics Windows Graphics Capture NativeMappedFrame (BGRA + row pitch).
            row_pitch_4 = w2 * 4 + 64
            raw_bgra = np.full((h2, row_pitch_4), 0xDD, dtype=np.uint8)
            src_bgra = rng.integers(0, 250, size=(h2, w2, 4), dtype=np.uint8)
            raw_bgra[:, : w2 * 4] = src_bgra.reshape(h2, w2 * 4)
            wgc_like_bgr = raw_bgra[:, : w2 * 4].reshape(h2, w2, 4)[:, :, :3]
            self.assertFalse(wgc_like_bgr.flags["C_CONTIGUOUS"])

            self.assertEqual(buf.write(wgc_like_bgr, 3.0, 300), 3)
            got_c = buf.read_latest()
            assert got_c is not None
            self.assertTrue(np.array_equal(got_c.image_bgr, src_bgra[:, :, :3]))

    def test_4_validation_errors_and_lifecycle(self) -> None:
        """Invalid inputs, attach mismatches, idempotent cleanup, and post-close guards."""
        # Geometry validation
        for bad_kwargs in (
            {"max_side": 128, "slots": 1},
            {"max_side": 128, "slots": 0},
            {"max_side": 0, "slots": 3},
            {"max_side": -1, "slots": 3},
        ):
            with self.assertRaises(ValueError):
                SharedFrameBuffer.create(**bad_kwargs)

        # Invalid attach targets
        with self.assertRaises(ValueError):
            SharedFrameBuffer.attach("")
        with self.assertRaises(CaptureError):
            SharedFrameBuffer.attach("nonexistent_gameassistance_shm_test_segment")

        kept_frame: CapturedFrame | None = None
        with SharedFrameBuffer.create(max_side=128, slots=3) as parent:
            # Undersized attach must fail cleanly with CaptureError.
            with self.assertRaises(CaptureError):
                SharedFrameBuffer.attach(parent.name, max_side=256, slots=3)

            # Seed one valid frame so we can confirm invalid writes do not corrupt it.
            good = np.full((32, 48, 3), 77, dtype=np.uint8)
            self.assertEqual(parent.write(good, 1.0, 10), 1)

            invalid_arrays = [
                np.zeros((32, 129, 3), dtype=np.uint8),   # width > max_side
                np.zeros((129, 32, 3), dtype=np.uint8),   # height > max_side
                np.zeros((32, 32, 4), dtype=np.uint8),    # 4 channels
                np.zeros((32, 32, 3), dtype=np.float32),  # float32
                np.zeros((0, 0, 3), dtype=np.uint8),      # 0x0
                np.zeros((32, 32), dtype=np.uint8),       # 2D
            ]
            for bad_arr in invalid_arrays:
                with self.assertRaises(ValueError):
                    parent.write(bad_arr, 2.0, 20)

            with self.assertRaises(ValueError):
                parent.read_latest(max_retries=0)

            # Buffer state & sequence counter remain intact after rejected writes.
            with SharedFrameBuffer.attach(parent.name, max_side=128, slots=3) as view:
                kept_frame = view.read_latest()
                assert kept_frame is not None
                self.assertEqual(kept_frame.seq, 1)
                self.assertTrue(np.array_equal(kept_frame.image_bgr, good))

                next_frame = np.full((16, 16, 3), 88, dtype=np.uint8)
                self.assertEqual(parent.write(next_frame, 3.0, 30), 2)
                kept_frame = view.read_latest()
                assert kept_frame is not None
                self.assertEqual(kept_frame.seq, 2)

            # Attached view exited cleanly without BufferError; close is idempotent.
            self.assertTrue(view.is_closed)
            view.close()

        # Parent exited cleanly without BufferError even while caller holds kept_frame.
        self.assertTrue(parent.is_closed)
        assert kept_frame is not None
        self.assertEqual(int(kept_frame.image_bgr[0, 0, 0]), 88)

        # close() and unlink() are idempotent.
        parent.close()
        parent.unlink()
        parent.unlink()

        # Using buffer after close() raises CaptureError.
        with self.assertRaises(CaptureError):
            parent.read_latest()
        with self.assertRaises(CaptureError):
            parent.write(np.zeros((8, 8, 3), dtype=np.uint8), 4.0, 40)
        with self.assertRaises(CaptureError):
            with parent:
                pass

    def test_5_cross_process_spawn_seqlock_stress(self) -> None:
        """Windows spawn child writes 300 multi-res frames; parent asserts 0 torn frames."""
        num_frames = 300
        ctx = mp.get_context("spawn")
        ready_evt = ctx.Event()
        done_evt = ctx.Event()

        torn_errors: list[str] = []
        latencies_ms: list[float] = []
        seen_seqs: set[int] = set()
        seen_resolutions: set[tuple[int, int]] = set()
        prev_seq = 0
        retry_exhausted_none = 0

        with SharedFrameBuffer.create(max_side=1280, slots=3) as buf:
            proc = ctx.Process(
                target=_spawn_writer_worker,
                args=(buf.name, 1280, 3, num_frames, ready_evt, done_evt),
            )
            proc.start()
            try:
                self.assertTrue(
                    ready_evt.wait(timeout=15.0),
                    "Spawned writer process did not signal ready in time.",
                )

                started = time.perf_counter()
                while not done_evt.is_set():
                    t0 = time.perf_counter()
                    frame = buf.read_latest()
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    if frame is None:
                        if prev_seq > 0:
                            retry_exhausted_none += 1
                        continue

                    latencies_ms.append(dt_ms)
                    if frame.seq < prev_seq:
                        torn_errors.append(
                            f"seq decreased: {frame.seq} < {prev_seq}"
                        )
                    prev_seq = frame.seq
                    seen_seqs.add(frame.seq)
                    seen_resolutions.add((frame.width, frame.height))

                    err = _verify_marked_frame(frame)
                    if err is not None:
                        torn_errors.append(err)

                # One guaranteed final read after child finishes all 300 writes.
                t0 = time.perf_counter()
                final_frame = buf.read_latest()
                dt_ms = (time.perf_counter() - t0) * 1000.0
                elapsed_s = time.perf_counter() - started

                proc.join(timeout=15.0)
                self.assertEqual(proc.exitcode, 0)
            finally:
                if proc.is_alive():
                    proc.terminate()
                    proc.join(timeout=5.0)

            self.assertIsNotNone(final_frame)
            assert final_frame is not None
            latencies_ms.append(dt_ms)
            self.assertEqual(final_frame.seq, num_frames)
            self.assertGreaterEqual(final_frame.seq, prev_seq)
            seen_seqs.add(final_frame.seq)
            seen_resolutions.add((final_frame.width, final_frame.height))
            final_err = _verify_marked_frame(final_frame)
            if final_err is not None:
                torn_errors.append(final_err)

        self.assertEqual(torn_errors, [], f"Torn/corrupt frames detected: {torn_errors[:5]}")
        self.assertGreater(len(latencies_ms), 0)
        self.assertGreaterEqual(len(seen_resolutions), 2)

        lat_sorted = sorted(latencies_ms)
        mean_ms = statistics.fmean(lat_sorted)
        p50_ms = statistics.median(lat_sorted)
        p95_ms = lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))]
        max_ms = lat_sorted[-1]
        write_hz = num_frames / elapsed_s if elapsed_s > 0 else 0.0

        print(
            f"\n[Seqlock spawn stress] frames={num_frames} ({write_hz:.1f} Hz, {elapsed_s:.2f}s) | "
            f"valid_reads={len(latencies_ms)} (unique_seq={len(seen_seqs)}, "
            f"retry_exhausted_none={retry_exhausted_none}) | torn=0 | "
            f"resolutions={len(seen_resolutions)}/{len(STRESS_RESOLUTIONS)} | "
            f"read_latest mean={mean_ms:.3f} ms, p50={p50_ms:.3f} ms, "
            f"p95={p95_ms:.3f} ms, max={max_ms:.3f} ms",
            flush=True,
        )

    def test_6_real_capture_smoke(self) -> None:
        """Smoke-test scaling and SHM round-trip using newest local PNG if available."""
        path = newest_capture()
        if path is None:
            self.skipTest("No PNG capture found in backend/captures/.")

        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        self.assertIsNotNone(image, "Could not decode newest capture PNG.")
        assert image is not None

        if image.ndim == 3 and image.shape[2] == 4:
            bgr = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
        elif image.ndim == 3 and image.shape[2] == 3:
            bgr = image
        else:
            self.fail(f"Unexpected PNG array shape: {image.shape}")

        height, width = bgr.shape[:2]
        new_w, new_h = scaled_size(width, height, 1280)
        if (new_w, new_h) != (width, height):
            bgr = cv2.resize(bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)

        with SharedFrameBuffer.create(max_side=1280, slots=3) as buf:
            seq = buf.write(bgr, captured_at=time.monotonic(), wgc_timespan=1)
            self.assertEqual(seq, 1)
            got = buf.read_latest()
            assert got is not None
            self.assertEqual((got.width, got.height, got.seq), (new_w, new_h, 1))
            self.assertTrue(np.array_equal(got.image_bgr, bgr))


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


class TestVideoRingBuffer(unittest.TestCase):
    """Unit and multithreaded concurrency tests for ``VideoRingBuffer``."""

    def test_1_empty_buffer_behavior(self) -> None:
        """Empty buffer reports zero stats, returns empty slices, and clears safely."""
        buf = VideoRingBuffer()
        self.assertEqual(buf.max_seconds, 15.0)
        self.assertEqual(buf.max_frames, 64)
        self.assertEqual(len(buf), 0)
        self.assertEqual(
            buf.stats(),
            {"frame_count": 0, "duration_s": 0.0, "total_bytes": 0},
        )
        self.assertEqual(buf.slice_seconds(5.0), [])
        self.assertEqual(buf.slice_seconds(0.0), [])
        self.assertEqual(buf.slice_seconds(-3.0), [])

        # Clearing an already empty buffer has no side effects.
        buf.clear()
        self.assertEqual(len(buf), 0)
        self.assertEqual(
            buf.stats(),
            {"frame_count": 0, "duration_s": 0.0, "total_bytes": 0},
        )

    def test_2_basic_append_and_exact_stats(self) -> None:
        """Appending frames (including equal timestamps) tracks exact stats & bytes."""
        buf = VideoRingBuffer(max_seconds=20.0, max_frames=16)

        f1 = _make_encoded_frame(10.0, payload_size=100, wgc_timespan=1)
        buf.append(f1)
        self.assertEqual(len(buf), 1)
        self.assertEqual(
            buf.stats(),
            {"frame_count": 1, "duration_s": 0.0, "total_bytes": 100},
        )

        # Equal timestamp is allowed; subsequent increasing timestamps track span.
        f2 = _make_encoded_frame(10.0, payload_size=250, wgc_timespan=2)
        f3 = _make_encoded_frame(12.5, payload_size=375, wgc_timespan=3)
        buf.append(f2)
        buf.append(f3)

        self.assertEqual(len(buf), 3)
        st = buf.stats()
        self.assertEqual(st["frame_count"], 3)
        self.assertAlmostEqual(st["duration_s"], 2.5, places=9)
        self.assertEqual(st["total_bytes"], 100 + 250 + 375)

        all_frames = buf.slice_seconds(100.0)
        self.assertEqual(all_frames, [f1, f2, f3])
        self.assertEqual(
            st["total_bytes"], sum(len(f.jpeg_bytes) for f in all_frames)
        )

        # clear() resets count and bytes cleanly.
        buf.clear()
        self.assertEqual(len(buf), 0)
        self.assertEqual(
            buf.stats(),
            {"frame_count": 0, "duration_s": 0.0, "total_bytes": 0},
        )

    def test_3_time_window_eviction(self) -> None:
        """Exact max_seconds boundary is kept; older frames evict; >=1 frame always kept."""
        buf = VideoRingBuffer(max_seconds=10.0, max_frames=64)

        f1 = _make_encoded_frame(100.0, payload_size=111)
        f2 = _make_encoded_frame(105.0, payload_size=222)
        f3 = _make_encoded_frame(110.0, payload_size=333)
        buf.append(f1)
        buf.append(f2)
        buf.append(f3)

        # Exact boundary: 110.0 - 10.0 == 100.0 -> f1 must still be retained.
        self.assertEqual(len(buf), 3)
        self.assertEqual(buf.slice_seconds(100.0), [f1, f2, f3])
        self.assertEqual(
            buf.stats(),
            {"frame_count": 3, "duration_s": 10.0, "total_bytes": 666},
        )

        # Moving past the boundary evicts f1 and subtracts its bytes accurately.
        f4 = _make_encoded_frame(110.5, payload_size=444)
        buf.append(f4)
        self.assertEqual(len(buf), 3)
        self.assertEqual(buf.slice_seconds(100.0), [f2, f3, f4])
        st = buf.stats()
        self.assertEqual(st["frame_count"], 3)
        self.assertAlmostEqual(st["duration_s"], 5.5, places=9)
        self.assertEqual(st["total_bytes"], 222 + 333 + 444)

        # Huge time jump evicts all previous frames but retains the newest 1 frame.
        f5 = _make_encoded_frame(500.0, payload_size=77)
        buf.append(f5)
        self.assertEqual(len(buf), 1)
        self.assertEqual(buf.slice_seconds(1.0), [f5])
        self.assertEqual(
            buf.stats(),
            {"frame_count": 1, "duration_s": 0.0, "total_bytes": 77},
        )

    def test_4_max_frames_hard_cap(self) -> None:
        """Rapidly appending beyond max_frames caps frame count and keeps exact bytes."""
        buf = VideoRingBuffer(max_seconds=60.0, max_frames=5)
        pushed: list[EncodedFrame] = []

        for idx in range(20):
            frame = _make_encoded_frame(
                10.0 + idx * 0.01,
                payload_size=50 + idx * 10,
                wgc_timespan=idx,
            )
            buf.append(frame)
            pushed.append(frame)
            self.assertLessEqual(len(buf), 5)

        remaining = buf.slice_seconds(100.0)
        expected = pushed[-5:]
        self.assertEqual(len(buf), 5)
        self.assertEqual(remaining, expected)
        self.assertEqual(
            buf.stats()["total_bytes"],
            sum(len(f.jpeg_bytes) for f in expected),
        )

        # Edge case: max_frames=1 always retains only the newest single frame.
        single = VideoRingBuffer(max_seconds=60.0, max_frames=1)
        for idx in range(5):
            f = _make_encoded_frame(1.0 + idx, payload_size=30 + idx)
            single.append(f)
            self.assertEqual(len(single), 1)
            self.assertEqual(
                single.stats(),
                {"frame_count": 1, "duration_s": 0.0, "total_bytes": 30 + idx},
            )

    def test_5_slice_seconds_behavior_and_static_screen_anchor(self) -> None:
        """slice_seconds handles <=0, partial/full windows, and tail-frame anchoring."""
        buf = VideoRingBuffer(max_seconds=30.0, max_frames=32)
        frames = [
            _make_encoded_frame(ts, payload_size=100 + i, wgc_timespan=i)
            for i, ts in enumerate((10.0, 12.0, 14.0, 16.0, 18.0))
        ]
        for f in frames:
            buf.append(f)

        # Non-positive windows return empty list.
        self.assertEqual(buf.slice_seconds(0.0), [])
        self.assertEqual(buf.slice_seconds(-5.0), [])

        # Partial window anchored to tail (18.0 - 4.0 = 14.0), oldest to newest.
        partial = buf.slice_seconds(4.0)
        self.assertEqual(partial, frames[2:])

        # Mutating returned shallow copy must not mutate internal deque.
        partial.clear()
        self.assertEqual(len(buf), 5)

        # Window larger than buffered span (and +inf) returns all frames in order.
        self.assertEqual(buf.slice_seconds(999.0), frames)
        self.assertEqual(buf.slice_seconds(float("inf")), frames)

        # Static screen simulation: frames are 120s older than current time.monotonic(),
        # yet slice_seconds still anchors to the tail frame rather than wall/monotonic now.
        static_buf = VideoRingBuffer(max_seconds=15.0, max_frames=32)
        stale_anchor = time.monotonic() - 120.0
        stale_frames = [
            _make_encoded_frame(stale_anchor + offset, payload_size=64)
            for offset in (0.0, 2.0, 4.0)
        ]
        for f in stale_frames:
            static_buf.append(f)

        self.assertEqual(static_buf.slice_seconds(2.5), stale_frames[1:])
        self.assertEqual(static_buf.slice_seconds(10.0), stale_frames)

    def test_6_validation_and_export_mp4_stub(self) -> None:
        """Invalid config/timestamps/NaN raise ValueError; export_mp4 raises NotImplementedError."""
        for bad_seconds in (0.0, -1.0, float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                VideoRingBuffer(max_seconds=bad_seconds)

        for bad_frames in (0, -1, -100):
            with self.assertRaises(ValueError):
                VideoRingBuffer(max_frames=bad_frames)

        buf = VideoRingBuffer(max_seconds=10.0, max_frames=10)
        for bad_ts in (float("nan"), float("inf"), float("-inf")):
            bad_frame = _make_encoded_frame(bad_ts)
            with self.assertRaises(ValueError):
                buf.append(bad_frame)

        valid = _make_encoded_frame(50.0, payload_size=200)
        buf.append(valid)

        # Backwards captured_at must raise ValueError without mutating buffer state.
        backwards_frame = _make_encoded_frame(49.999, payload_size=99)
        with self.assertRaises(ValueError):
            buf.append(backwards_frame)
        self.assertEqual(len(buf), 1)
        self.assertEqual(buf.stats()["total_bytes"], 200)

        with self.assertRaises(ValueError):
            buf.slice_seconds(float("nan"))

        with self.assertRaises(NotImplementedError):
            buf.export_mp4(5.0)

    def test_7_multithreaded_concurrent_append_and_reads(self) -> None:
        """High-rate writer thread + concurrent reader threads stay consistent and error-free."""
        buf = VideoRingBuffer(max_seconds=5.0, max_frames=32)
        total_writes = 1000
        stop_event = threading.Event()
        errors: list[BaseException] = []
        read_counts = [0, 0, 0, 0]

        def writer() -> None:
            try:
                for idx in range(1, total_writes + 1):
                    frame = _make_encoded_frame(
                        captured_at=100.0 + idx * 0.02,
                        payload_size=100 + (idx % 300),
                        wgc_timespan=idx,
                    )
                    buf.append(frame)
            except BaseException as exc:  # pragma: no cover - surfaced via assertion
                errors.append(exc)
            finally:
                stop_event.set()

        def reader(worker_idx: int) -> None:
            try:
                window = 1.0 + worker_idx * 1.5
                while not stop_event.is_set() or read_counts[worker_idx] == 0:
                    sliced = buf.slice_seconds(window)
                    if len(sliced) > buf.max_frames:
                        raise AssertionError(
                            f"Slice exceeded max_frames: {len(sliced)} > {buf.max_frames}"
                        )
                    for i in range(1, len(sliced)):
                        if sliced[i].captured_at < sliced[i - 1].captured_at:
                            raise AssertionError(
                                "Non-monotonic timestamps in slice: "
                                f"{sliced[i].captured_at} < {sliced[i - 1].captured_at}"
                            )

                    st = buf.stats()
                    if st["frame_count"] > buf.max_frames:
                        raise AssertionError(f"Stats frame_count overflow: {st}")
                    if st["total_bytes"] < 0 or st["duration_s"] < 0.0:
                        raise AssertionError(f"Negative stats value: {st}")
                    if st["frame_count"] < 2 and st["duration_s"] != 0.0:
                        raise AssertionError(f"Non-zero duration for <2 frames: {st}")

                    read_counts[worker_idx] += 1
            except BaseException as exc:  # pragma: no cover - surfaced via assertion
                errors.append(exc)

        writer_thread = threading.Thread(target=writer, name="video-writer")
        reader_threads = [
            threading.Thread(target=reader, args=(i,), name=f"video-reader-{i}")
            for i in range(len(read_counts))
        ]

        for t in reader_threads:
            t.start()
        writer_thread.start()

        writer_thread.join(timeout=15.0)
        for t in reader_threads:
            t.join(timeout=15.0)

        self.assertFalse(writer_thread.is_alive())
        for t in reader_threads:
            self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(all(c > 0 for c in read_counts))

        remaining = buf.slice_seconds(float("inf"))
        final_stats = buf.stats()
        self.assertEqual(final_stats["frame_count"], len(remaining))
        self.assertEqual(len(buf), len(remaining))
        self.assertLessEqual(len(remaining), buf.max_frames)
        self.assertEqual(
            final_stats["total_bytes"],
            sum(len(f.jpeg_bytes) for f in remaining),
        )
        self.assertEqual(remaining[-1].wgc_timespan, total_writes)


if __name__ == "__main__":
    unittest.main()
