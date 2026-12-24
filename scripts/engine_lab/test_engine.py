"""Run from this folder with ../../.venv/bin/python -m unittest."""

import unittest

import pyarrow as pa

from engine import DEFAULT, Lab, fused, validate


def batch(keys, sales, refunds):
    return pa.record_batch(
        [pa.array(x, type=pa.int32()) for x in (keys, sales, refunds)],
        names=["channel", "gross", "refund"],
    )


class EngineChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab = Lab()

    @classmethod
    def tearDownClass(cls):
        cls.lab.close()

    def test_partial_validity_byte_and_thresholds(self):
        data = batch([0, 0, 1, 2], [14999, 15000, 17000, 15000], [0, None, 2000, 15000])
        out, trace = fused([data], dict(DEFAULT, floor=15000), self.lab.kernel)
        self.assertEqual(
            out,
            [
                (0, 1, 15000, 15000, 0, 1),
                (1, 1, 17000, 15000, 1, 1),
                (2, 1, 15000, 0, 1, 0),
            ],
        )
        self.assertEqual(list(trace), [1])

    def test_vector_switch_and_tail(self):
        for width in (512, 2048, 8192):
            n = width * 2 + 1
            data = batch([0] * n, [100] * n, [0] * width + [None] * width + [10])
            out, trace = fused([data], dict(DEFAULT, width=width), self.lab.kernel)
            self.assertEqual(list(trace), [0, 1, 0])
            self.assertEqual(out, [(0, n, n * 100, n * 100 - 10, 1, 0)])

    def test_bad_key(self):
        for k in (-1, 6, None):
            with self.assertRaises(ValueError):
                fused([batch([k], [10], [0])], DEFAULT, self.lab.kernel)

    def test_empty(self):
        self.assertEqual(fused([], DEFAULT, self.lab.kernel), ([], bytearray()))

    def test_only_declared_plans(self):
        for extra in [
            {"key": "1; select 1"},
            {"floor": False},
            {"width": 7},
            {"path": "other"},
        ]:
            with self.assertRaises(ValueError):
                validate({**DEFAULT, **extra})

    def test_filter_placement_matches_sql(self):
        cfg = dict(DEFAULT, rows=100000, floor=15000, key="market")
        before = self.lab.run(dict(cfg, filter="DuckDB"))
        after = self.lab.run(cfg)
        self.assertEqual(before["rows"], after["rows"])
        self.assertLess(len(before["trace"]), len(after["trace"]))
        self.assertIn("WHERE", before["scan"])
        self.assertNotIn("WHERE", after["scan"])

    def test_median_uses_only_sql(self):
        result = self.lab.run(dict(DEFAULT, rows=100000, metric="Median"))
        self.assertIsNone(result["scan"])
        self.assertFalse(result["trace"])
        self.assertEqual(result["samples"]["cpp"], [])
        self.assertEqual(len(result["rows"]), 6)


if __name__ == "__main__":
    unittest.main()
