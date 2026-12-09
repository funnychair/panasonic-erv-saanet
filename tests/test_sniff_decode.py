import unittest

from tools.sniff_decode import autobaud, channel_edges, decode_channel


def waveform(payload: bytes, baud=9600, sample_us=5, idle_bits=6):
    bit = 1.0 / baud
    step = sample_us / 1_000_000
    t = 0.0
    samples = []

    def hold(level, duration):
        nonlocal t
        end = t + duration
        while t < end:
            samples.append((t, level))
            t += step

    hold(1, idle_bits * bit)
    for byte in payload:
        hold(0, bit)  # start
        for i in range(8):
            hold((byte >> i) & 1, bit)
        hold(1, bit)  # stop
    hold(1, 10 * bit)
    return samples


class SniffDecodeTests(unittest.TestCase):
    def test_decodes_known_frame(self):
        payload = bytes.fromhex("A5A55A5A0E000109")
        samples = waveform(payload)
        times = [s[0] for s in samples]
        levels = [s[1] for s in samples]
        edges = channel_edges(times, levels)
        self.assertEqual(autobaud(edges), 9600.0)
        frames = decode_channel(edges, 9600.0)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][1], payload)

    def test_splits_frames_on_idle_gap(self):
        samples = waveform(bytes.fromhex("A5A55A5A0E000109"))
        start = samples[-1][0] + 0.01
        step = 5 / 1_000_000
        t = start
        second = []
        def hold(level, duration):
            nonlocal t
            end = t + duration
            while t < end:
                second.append((t, level))
                t += step
        bit = 1 / 9600
        for byte in bytes.fromhex("A5A55A5A0E000000"):
            hold(0, bit)
            for i in range(8):
                hold((byte >> i) & 1, bit)
            hold(1, bit)
        samples = samples + second
        times = [s[0] for s in samples]
        levels = [s[1] for s in samples]
        frames = decode_channel(channel_edges(times, levels), 9600.0)
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[1][1], bytes.fromhex("A5A55A5A0E000000"))


if __name__ == "__main__":
    unittest.main()
