import json
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import twig_analyze as ta  # noqa: E402


def block(exp, i, arm, metric, p99, partial=0, cycles=200):
    return {"ev": "block", "id": exp, "block": i, "arm": arm, "cycles": cycles, "misses": 0,
            "mean_ns": p99 // 2, "p50_ns": p99 // 2, "p99_ns": p99, "max_ns": p99,
            "metric_mean": metric, "metric_var": 1.0, "metric_n": cycles,
            "washout_cycles": 25, "partial": partial}


def write(events):
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    for e in events:
        f.write(json.dumps(e) + "\n")
    f.close()
    return f.name


class Distributions(unittest.TestCase):
    def test_t_cdf_reference_values(self):
        # reference: scipy.stats.t.sf
        self.assertAlmostEqual(2 * (1 - ta.t_cdf(2.0, 10)), 0.0733880, places=6)
        self.assertAlmostEqual(2 * (1 - ta.t_cdf(2.228138852, 10)), 0.05, places=6)
        self.assertAlmostEqual(ta.t_cdf(-1.0, 5), 0.1816087, places=6)
        self.assertAlmostEqual(2 * (1 - ta.t_cdf(1.959963985, 1e7)), 0.05, places=5)

    def test_type_one_error_is_controlled(self):
        rng = random.Random(1234)
        trials, fp_t, fp_av = 4000, 0, 0
        for _ in range(trials):
            d = [rng.gauss(0, 1) for _ in range(10)]
            fp_t += ta.paired_t(d)[1] < 0.05
            fp_av += ta.msprt_pvalue(d) < 0.05
        self.assertLess(abs(fp_t / trials - 0.05), 0.012)
        self.assertLessEqual(fp_av / trials, 0.05)

    def test_power_detects_real_effect(self):
        rng = random.Random(7)
        d = [rng.gauss(-1.0, 1) for _ in range(15)]
        self.assertLess(ta.paired_t(d)[1], 0.01)


class Verdicts(unittest.TestCase):
    def experiment(self, treat_metric, treat_p99, trips=0, state="done", n_pairs=10):
        ev = [{"ev": "exp_start", "id": "e1", "key": "filter", "control": 0, "treatment": 1}]
        rng = random.Random(3)
        for p in range(n_pairs):
            arms = ["C", "T"] if rng.random() < 0.5 else ["T", "C"]
            for k, arm in enumerate(arms):
                m = (treat_metric if arm == "T" else 1.0) + rng.gauss(0, 0.02)
                lat = treat_p99 if arm == "T" else 10000
                ev.append(block("e1", 2 * p + k, arm, m, lat + rng.randrange(0, 200)))
        ev.append({"ev": "exp_end", "id": "e1", "state": state, "trips": trips})
        return ta.summarise(write(ev))["experiments"][0]

    def test_ship_when_better_and_latency_noninferior(self):
        self.assertEqual(self.experiment(0.5, 10100)["verdict"], "SHIP_TREATMENT")

    def test_better_but_slower_is_not_shipped(self):
        self.assertEqual(self.experiment(0.5, 30000)["verdict"], "BETTER_BUT_LATENCY_UNPROVEN")

    def test_worse_keeps_control(self):
        self.assertEqual(self.experiment(1.5, 10000)["verdict"], "KEEP_CONTROL")

    def test_guardrail_trip_rejects(self):
        r = self.experiment(0.5, 10000, trips=1, state="aborted", n_pairs=1)
        self.assertEqual(r["verdict"], "REJECT_TREATMENT_GUARDRAIL")

    def test_partial_blocks_void_their_pair(self):
        ev = [{"ev": "exp_start", "id": "e2", "key": "k", "control": 0, "treatment": 1},
              block("e2", 0, "C", 1.0, 1000), block("e2", 1, "T", 0.1, 1000, partial=1)]
        d, _, _ = ta.pairs(ta.load(write(ev))[0]["e2"].blocks, "metric_mean")
        self.assertEqual(d, [])

    def test_rollback_and_aa_summary(self):
        ev = [{"ev": "rollback_applied", "latency_us": 4100.0},
              {"ev": "rollback_applied", "latency_us": 5200.0},
              {"ev": "drop", "lost": 2}]
        s = ta.summarise(write(ev))
        self.assertEqual(s["rollback_latency_us"]["max"], 5200.0)
        self.assertEqual(s["drops"], 2)


class Live(unittest.TestCase):
    def test_follow_reports_running_experiment(self):
        import io
        import contextlib
        ev = [{"ev": "exp_start", "id": "live", "key": "k", "control": 0, "treatment": 1}]
        for p in range(6):
            ev += [block("live", 2 * p, "C", 1.0 + 0.01 * p, 1000), block("live", 2 * p + 1, "T", 0.2, 1000)]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ta.follow(write(ev), False, 0.0, once=True)
        out = buf.getvalue()
        self.assertIn("[live] state=incomplete pairs=6", out)
        self.assertIn("safe to stop early", out)

    def test_alpha_is_configurable(self):
        self.assertEqual(ta.main([write([]), "--alpha", "0.01"]), 0)
        self.assertEqual(ta.ALPHA, 0.01)
        ta.ALPHA = 0.05


if __name__ == "__main__":
    unittest.main()
