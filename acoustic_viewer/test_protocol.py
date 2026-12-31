import struct
import unittest

from protocol import FRAME_SIZE, MAGIC, SAMPLE_COUNT, FrameDecoder


def make_frame(sequence, samples):
    return MAGIC + struct.pack(f"<I{SAMPLE_COUNT}h", sequence, *samples)


class FrameDecoderTests(unittest.TestCase):
    def test_decodes_split_frames_and_signed_samples(self):
        samples = tuple(index * 100 - 700 for index in range(SAMPLE_COUNT))
        frame = make_frame(42, samples)
        decoder = FrameDecoder()

        self.assertEqual(decoder.feed(frame[:11]), [])
        self.assertEqual(decoder.feed(frame[11:]), [(42, samples)])
        self.assertEqual(FRAME_SIZE, len(frame))

    def test_resynchronizes_after_noise_and_counts_missing_frames(self):
        first = tuple(range(SAMPLE_COUNT))
        second = tuple(-value for value in range(SAMPLE_COUNT))
        decoder = FrameDecoder()

        decoded = decoder.feed(b"noiseA" + make_frame(10, first) + make_frame(13, second))

        self.assertEqual(decoded, [(10, first), (13, second)])
        self.assertEqual(decoder.dropped_frames, 2)

    def test_accepts_sequence_wraparound(self):
        samples = (123,) * SAMPLE_COUNT
        decoder = FrameDecoder()

        decoded = decoder.feed(make_frame(0xFFFFFFFF, samples) + make_frame(0, samples))

        self.assertEqual([sequence for sequence, _ in decoded], [0xFFFFFFFF, 0])
        self.assertEqual(decoder.dropped_frames, 0)


if __name__ == "__main__":
    unittest.main()
