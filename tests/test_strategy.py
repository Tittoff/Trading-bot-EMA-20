import unittest

from strategy import ema, signal, target_position


class TestEma(unittest.TestCase):
    def test_needs_enough_values(self):
        with self.assertRaises(ValueError):
            ema([1.0, 2.0], 5)

    def test_seed_is_sma(self):
        values = [1, 2, 3, 4, 5]
        result = ema(values, 3)
        self.assertIsNone(result[0])
        self.assertIsNone(result[1])
        self.assertAlmostEqual(result[2], 2.0)

    def test_known_values(self):
        values = [10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24]
        result = ema(values, 5)
        k = 2 / 6
        expected = 12.0
        for v in values[5:]:
            expected = v * k + expected * (1 - k)
            self.assertAlmostEqual(result[values.index(v)], expected)

    def test_matches_reference_series(self):
        values = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42,
                  45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28]
        result = ema(values, 10)
        # Seeded with SMA(10) = 45.005, k = 2/11
        k = 2 / 11
        expected = sum(values[:10]) / 10
        for v in values[10:]:
            expected = v * k + expected * (1 - k)
        self.assertAlmostEqual(result[-1], expected, places=6)


class TestSignal(unittest.TestCase):
    def test_open_long_when_above_ema_and_flat(self):
        self.assertEqual(signal([100, 101], [99, 100], False), "open_long")

    def test_hold_when_above_ema_and_already_long(self):
        self.assertEqual(signal([100, 101], [99, 100], True), "hold")

    def test_close_long_when_below_ema(self):
        self.assertEqual(signal([101, 99], [100, 100], True), "close_long")

    def test_hold_when_below_ema_and_flat(self):
        self.assertEqual(signal([101, 99], [100, 100], False), "hold")

    def test_hold_on_insufficient_data(self):
        self.assertEqual(signal([100], [None], False), "hold")
        self.assertEqual(signal([], [], False), "hold")


if __name__ == "__main__":
    unittest.main()


class TestTargetPosition(unittest.TestCase):
    def test_long_when_above_ema(self):
        self.assertEqual(target_position([100, 101], [99, 100]), "long")

    def test_short_when_below_ema(self):
        self.assertEqual(target_position([101, 99], [100, 100]), "short")

    def test_flat_when_below_ema_and_short_disabled(self):
        self.assertEqual(target_position([101, 99], [100, 100], allow_short=False), "flat")

    def test_hold_when_exactly_on_ema(self):
        self.assertEqual(target_position([100], [100]), "hold")

    def test_hold_on_insufficient_data(self):
        self.assertEqual(target_position([100], [None]), "hold")
        self.assertEqual(target_position([], []), "hold")
