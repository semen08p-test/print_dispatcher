import unittest
from core import schedule_orders, RuleError, format_schedule


class TestF04(unittest.TestCase):
    def test_a(self):
        r = schedule_orders(0, 0, [8, 4, 3], version="v1")
        self.assertEqual(r.assignments, ["A", "B", "B"])
        self.assertEqual(r.end_minute, 8)
        self.assertEqual(format_schedule(r), "A, B, B; конец на минуте 8")

    def test_b(self):
        r = schedule_orders(5, 0, [5], version="v1")
        self.assertEqual(r.assignments, ["B"])
        self.assertEqual(r.end_minute, 5)

    def test_c_invalid(self):
        with self.assertRaises(RuleError):
            schedule_orders(0, 3, [1, 0], version="v1")

    def test_f05_repeat_a(self):
        r = schedule_orders(0, 0, [8, 4, 3], version="v2")
        self.assertEqual(r.assignments, ["B", "A", "A"])
        self.assertEqual(r.end_minute, 8)

    def test_f05_case_d(self):
        r = schedule_orders(2, 2, [5, 3, 2, 4], version="v2")
        self.assertEqual(r.assignments, ["B", "A", "A", "B"])
        self.assertEqual(r.end_minute, 11)

    def test_f05_repeat_b_same_as_v1(self):
        r = schedule_orders(5, 0, [5], version="v2")
        self.assertEqual(r.assignments, ["B"])
        self.assertEqual(r.end_minute, 5)

    def test_f05_repeat_c_same_as_v1(self):
        with self.assertRaises(RuleError):
            schedule_orders(0, 3, [1, 0], version="v2")

    def test_boundary_single(self):
        r = schedule_orders(0, 0, [1], version="v1")
        self.assertEqual(r.assignments, ["A"])
        self.assertEqual(r.end_minute, 1)

    def test_negative_start_rejected(self):
        with self.assertRaises(RuleError):
            schedule_orders(-1, 0, [5], version="v1")

    def test_empty_queue_rejected(self):
        with self.assertRaises(RuleError):
            schedule_orders(0, 0, [], version="v1")

    def test_non_int_duration_rejected(self):
        with self.assertRaises(RuleError):
            schedule_orders(0, 0, [1, '2'], version="v1")

    def test_format_schedule(self):
        r = schedule_orders(0, 0, [5, 3], version='v1')
        self.assertEqual(format_schedule(r), 'A, B; конец на минуте 5')

    def test_tie_v1_goes_to_a(self):
        r = schedule_orders(10, 10, [5], version='v1')
        self.assertEqual(r.assignments, ['A'])
        self.assertEqual(r.starts, [10])
        self.assertEqual(r.ends, [15])

    def test_tie_v2_goes_to_b(self):
        r = schedule_orders(10, 10, [5], version='v2')
        self.assertEqual(r.assignments, ['B'])
        self.assertEqual(r.starts, [10])
        self.assertEqual(r.ends, [15])

    def test_does_not_mutate_input(self):
        durations = [8, 4, 3]
        original = list(durations)
        schedule_orders(0, 0, durations, version='v1')
        self.assertEqual(durations, original)


if __name__ == "__main__":
    unittest.main()
