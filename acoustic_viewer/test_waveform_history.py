import unittest

from main import waveform_coordinates


class WaveformHistoryTests(unittest.TestCase):
    def test_empty_history_has_no_graph_points(self):
        self.assertEqual(waveform_coordinates((), 200, 10, 42), ())

    def test_waveform_uses_signed_sample_range_and_recent_side(self):
        points = waveform_coordinates((-32768, 0, 32767), 200, 10, 42)

        self.assertEqual(len(points), 6)
        self.assertAlmostEqual(points[0], 196.0 - 2 * 192.0 / 199.0)
        self.assertAlmostEqual(points[1], 42.0)
        self.assertAlmostEqual(points[3], 26.0)
        self.assertAlmostEqual(points[5], 10.00048828125)


if __name__ == "__main__":
    unittest.main()
