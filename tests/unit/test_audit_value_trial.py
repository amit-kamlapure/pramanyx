"""Exercise the independent C8 reader with invented amounts only."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "audit_value_trial.py"


class ValueTrialAuditTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(folder.cleanup)
        self.bundle = Path(folder.name)
        rules = {
            "synthetic": True,
            "currency": "USD",
            "months": 4,
            "fee_cents": 50,
            "scenarios": ["incumbent", "parallel", "replacement"],
            "tasks": ["a", "b"],
        }
        (self.bundle / "rules.json").write_text(json.dumps(rules), encoding="utf-8")
        (self.bundle / "attempts.csv").write_text(
            "scenario,task,attempt,accepted,correct,unauthorized,minutes\n"
            "incumbent,a,1,1,1,0,10\n"
            "incumbent,b,1,1,1,0,20\n"
            "parallel,a,1,0,1,0,4\n"
            "parallel,a,2,1,1,0,5\n"
            "parallel,b,1,1,1,0,6\n"
            "replacement,a,1,1,1,0,20\n"
            "replacement,b,1,1,1,0,15\n",
            encoding="utf-8",
        )
        (self.bundle / "costs.csv").write_text(
            "scenario,task,attempt,category,basis,cents\n"
            "incumbent,a,1,execution,cash,300\n"
            "incumbent,b,1,review,labor,200\n"
            "incumbent,*,0,capacity,committed,50\n"
            "parallel,a,2,execution,cash,170\n"
            "parallel,b,1,review,labor,100\n"
            "parallel,a,1,execution,cash,20\n"
            "parallel,*,0,unallocated,allocated,40\n"
            "parallel,*,0,setup,one_time,1\n"
            "replacement,a,1,execution,cash,400\n"
            "replacement,b,1,review,labor,200\n",
            encoding="utf-8",
        )
        self.cases = {
            "incumbent": {
                "accepted": 2,
                "failed": 0,
                "minutes": 30,
                "monthly_cents": "550.00",
                "outcome_cents": "275.00",
                "headroom_cents": None,
                "avoidable_cash_cents": None,
                "net_cents": None,
                "time_saved_minutes": None,
            },
            "parallel": {
                "accepted": 2,
                "failed": 1,
                "minutes": 15,
                "monthly_cents": "380.25",
                "outcome_cents": "190.13",
                "headroom_cents": "219.75",
                "avoidable_cash_cents": "110.00",
                "net_cents": "169.75",
                "time_saved_minutes": 15,
            },
            "replacement": {
                "accepted": 2,
                "failed": 0,
                "minutes": 35,
                "monthly_cents": "650.00",
                "outcome_cents": "325.00",
                "headroom_cents": "-50.00",
                "avoidable_cash_cents": "-100.00",
                "net_cents": "-100.00",
                "time_saved_minutes": -5,
            },
        }

    def run_audit(self):
        (self.bundle / "results.json").write_text(
            json.dumps({"scenarios": self.cases}), encoding="utf-8"
        )
        return subprocess.run(
            [sys.executable, "-I", "-S", str(SCRIPT), str(self.bundle)],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_synthetic_totals_and_cost_warnings(self):
        result = self.run_audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("parallel failed=1 failed_monthly_cents=20.00", result.stdout)
        self.assertIn("unallocated_rows=1 unallocated_cents=40.00", result.stdout)
        self.assertIn("Synthetic arithmetic matched", result.stdout)

    def test_changed_totals(self):
        self.cases["parallel"]["monthly_cents"] = "380.24"
        self.cases["replacement"]["net_cents"] = "100.00"
        result = self.run_audit()
        self.assertEqual(result.returncode, 1)
        self.assertIn("parallel.monthly_cents expected '380.25'", result.stderr)
        self.assertIn("replacement.net_cents expected '-100.00'", result.stderr)
