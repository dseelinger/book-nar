import unittest

from booknar import gpu


class MemoryCap(unittest.TestCase):
    def test_the_cap_is_the_free_memory_less_the_margin_as_a_float_fraction_of_the_card(self):
        cap, fraction = gpu.memory_cap(15000, 16000, margin_mb=1000)
        self.assertEqual(cap, 14000)
        self.assertIsInstance(fraction, float)
        self.assertAlmostEqual(fraction, 14000 / 16000)

    def test_the_default_margin_is_cap_margin_mb(self):
        self.assertEqual(gpu.memory_cap(14000, 16303)[0], 14000 - gpu.CAP_MARGIN_MB)

    def test_free_memory_above_the_total_is_read_as_the_total(self):
        cap, fraction = gpu.memory_cap(17000, 16000, margin_mb=1000)
        self.assertEqual(cap, 15000)
        self.assertLessEqual(fraction, 1.0)

    def test_memory_this_process_already_holds_counts_as_free(self):
        self.assertEqual(gpu.memory_cap(9000, 16000, held_mb=4500, margin_mb=1000)[0], 12500)

    def test_free_memory_no_larger_than_the_margin_is_refused_naming_both(self):
        for free in (1000, 400):
            with self.subTest(free=free), self.assertRaises(ValueError) as caught:
                gpu.memory_cap(free, 16000, margin_mb=1000)
            self.assertIn(f"{free:,} MB free", str(caught.exception))
            self.assertIn("1,000 MB", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
