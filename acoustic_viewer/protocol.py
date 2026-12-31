import struct


MAGIC = b"AC"
SAMPLE_COUNT = 16
FRAME_SIZE = 6 + SAMPLE_COUNT * 2
UINT32_MASK = 0xFFFFFFFF
UINT32_HALF_RANGE = 0x80000000


class FrameDecoder:
    """Decode framed microphone samples from an arbitrary byte stream."""

    def __init__(self):
        self._buffer = bytearray()
        self._last_sequence = None
        self.dropped_frames = 0

    def feed(self, data):
        self._buffer.extend(data)
        frames = []

        while True:
            marker_index = self._buffer.find(MAGIC)
            if marker_index < 0:
                keep_trailing_a = self._buffer.endswith(MAGIC[:1])
                self._buffer[:] = MAGIC[:1] if keep_trailing_a else b""
                break

            if marker_index:
                del self._buffer[:marker_index]
            if len(self._buffer) < FRAME_SIZE:
                break

            sequence = struct.unpack_from("<I", self._buffer, 2)[0]
            if self._last_sequence is not None:
                distance = (sequence - self._last_sequence) & UINT32_MASK
                if distance == 0 or distance >= UINT32_HALF_RANGE:
                    del self._buffer[0]
                    continue
                self.dropped_frames += distance - 1

            samples = struct.unpack_from(f"<{SAMPLE_COUNT}h", self._buffer, 6)
            frames.append((sequence, samples))
            self._last_sequence = sequence
            del self._buffer[:FRAME_SIZE]

        return frames
