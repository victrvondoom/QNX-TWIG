import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from twig import agents, kb, report  # noqa: E402
from twig.flagsmith import Flagsmith, desired_values, sync  # noqa: E402
from twig.llm import LLMError, extract_json  # noqa: E402
from twig.target import Spec, Target, TwigError, resolve_value  # noqa: E402
from fakes import CATALOG, FakeTwigctl, ScriptedLLM, synthetic_events  # noqa: E402


def target():
    fake = FakeTwigctl()
    return Target(fake), fake


class TargetTests(unittest.TestCase):
    def test_resolve_value_respects_schema(self):
        enum, ints, flag = CATALOG
        self.assertEqual(resolve_value(enum, "kalman"), 1)
        self.assertIsNone(resolve_value(enum, "lstm"))
        self.assertIsNone(resolve_value(ints, 10))
        self.assertEqual(resolve_value(flag, "true"), 1)

    def test_rejection_raises_with_reasons(self):
        t, _ = target()
        with self.assertRaises(TwigError) as cm:
            t.set("filter", "lstm")
        self.assertIn("outside declared schema", cm.exception.reasons[0])

    def test_spec_args_round_trip(self):
        s = Spec.from_dict({"key": "gate", "control": False, "treatment": True, "blocks": "4"})
        self.assertEqual(s.args()[:3], ["gate", "false", "true"])
        self.assertIn("blocks=4", s.args())


class KnowledgeBase(unittest.TestCase):
    def test_every_chunk_has_source(self):
        chunks = kb.load()
        self.assertGreaterEqual(len(chunks), 12)
        self.assertTrue(all(c.source and c.text for c in chunks))
        self.assertEqual(len({c.id for c in chunks}), len(chunks))

    def test_api_names_retrieve_the_right_note(self):
        idx = kb.default_index()
        self.assertEqual(idx.search("MsgSendPulse non-blocking", 1)[0][1].id, "pulses")
        self.assertEqual(idx.search("name_open _IO_CONNECT reply", 1)[0][1].id, "name-attach")
        self.assertEqual(idx.search("what if twigd crashes heartbeat", 1)[0][1].id, "twig-failsafe")


class Planning(unittest.TestCase):
    def test_rule_planner_accepted_by_target(self):
        t, fake = target()
        res = agents.plan("test kalman vs ema blocks=10", t, agents.RulePlanner())
        self.assertTrue(res.accepted)
        self.assertEqual(res.spec.control, "ema")       # current value is the control
        self.assertEqual(res.spec.treatment, "kalman")
        self.assertEqual(fake.calls[-1][0], "validate")  # target decided, not the host

    def test_llm_revises_after_on_target_rejection(self):
        t, _ = target()
        bad = '{"key":"filter","control":"ema","treatment":"kalman","id":"k","block_ms":50,"blocks":10,"washout":10,"guard":3,"seed":1}'
        good = 'Sure:\n```json\n{"key":"filter","control":"ema","treatment":"kalman","id":"k","block_ms":500,"blocks":10,"washout":10,"guard":3,"seed":1,"rationale":"r"}\n```'
        llm = ScriptedLLM([bad, good])
        res = agents.plan("compare kalman with ema", t, agents.LLMPlanner(llm))
        self.assertTrue(res.accepted)
        self.assertIn("REJECTED by the on-target safety authority", llm.prompts[1])
        self.assertIn("block shorter than 2 telemetry windows", llm.prompts[1])
        self.assertEqual([x.agent for x in res.transcript].count("safety@qnx"), 2)

    def test_invalid_values_never_reach_target(self):
        t, fake = target()
        llm = ScriptedLLM(['{"key":"filter","control":"ema","treatment":"lstm","blocks":10}'] * 2)
        res = agents.plan("try lstm", t, agents.LLMPlanner(llm), max_rounds=2)
        self.assertFalse(res.accepted)
        self.assertFalse(any(c[0] in ("validate", "start") for c in fake.calls))

    def test_ask_drops_invented_citations(self):
        llm = ScriptedLLM(["Use MsgSendPulse [pulses]; see also [made-up-note]."])
        ans = agents.ask("how to send a pulse", llm)
        self.assertEqual(ans.cited, ["pulses"])
        self.assertEqual(ans.invalid_citations, ["made-up-note"])

    def test_extract_json_handles_escaped_quotes(self):
        self.assertEqual(extract_json('x {"a": "say \\"hi\\" }"} y')["a"], 'say "hi" }')
        with self.assertRaises(LLMError):
            extract_json("no json here")


class FlagsmithSync(unittest.TestCase):
    FLAGS = [
        {"feature": {"name": "qnx_filter"}, "enabled": True, "feature_state_value": "kalman"},
        {"feature": {"name": "qnx_gate"}, "enabled": True, "feature_state_value": None},
        {"feature": {"name": "qnx_pf_particles"}, "enabled": True, "feature_state_value": 99999},
        {"feature": {"name": "qnx_unknown"}, "enabled": True, "feature_state_value": 1},
        {"feature": {"name": "festive_deals"}, "enabled": True, "feature_state_value": None},
    ]

    def test_desired_values_uses_prefix_and_enabled(self):
        d = desired_values(self.FLAGS)
        self.assertEqual(d, {"filter": "kalman", "gate": True, "pf_particles": 99999, "unknown": 1})

    def test_sync_applies_and_refuses_through_target(self):
        t, fake = target()
        fs = Flagsmith(env_key="x")
        with mock.patch.object(fs, "flags", return_value=self.FLAGS):
            rep = sync(fs, t, identity="car-17")
        self.assertEqual(sorted(a["key"] for a in rep.applied), ["filter", "gate"])
        self.assertEqual(rep.refused[0]["key"], "pf_particles")
        self.assertEqual(rep.unknown, ["unknown"])
        self.assertEqual(fake._flag("filter")["value"], 1)

    def test_dry_run_changes_nothing(self):
        t, fake = target()
        fs = Flagsmith(env_key="x")
        with mock.patch.object(fs, "flags", return_value=self.FLAGS):
            sync(fs, t, dry_run=True)
        self.assertFalse(any(c[0] == "set" for c in fake.calls))


class Report(unittest.TestCase):
    def test_report_renders_charts_tables_and_escapes(self):
        ev = synthetic_events()
        for e in ev:
            if e["ev"] == "window":
                e["app"] = "<script>x</script>"
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(json.dumps(e) for e in ev))
        page = report.render(f.name, transcript=[{"agent": "safety@qnx", "text": "accepted", "data": None}])
        self.assertIn("SHIP_TREATMENT", page)
        self.assertIn("<svg", page)
        self.assertIn("rollback", page)
        self.assertIn("4400.0 µs", page)
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)


if __name__ == "__main__":
    unittest.main()


# --- EVT twin: must reproduce the C golden output (target/tests/evt_test.c) ---
def _vectors():
    import pathlib
    import re
    src = (pathlib.Path(__file__).resolve().parents[2] / "target/tests/evt_vectors.inc").read_text()
    return [float(v) for v in re.findall(r"-?\d+\.\d+(?:e[-+]?\d+)?", src)]


def test_evt_twin_matches_c_golden():
    from twig import evt
    x = _vectors()
    assert len(x) == 64
    f = evt.fit(x, 140000.0, k=1.0)
    assert abs(f.mu - 99930.991032) < 1e-3
    assert abs(f.beta - 6155.532310) < 1e-3
    assert abs(f.p_exceed / 1.488219348e-03 - 1) < 1e-6
    assert abs(f.p_exceed_lo / 5.058577615e-04 - 1) < 1e-6
    assert abs(f.pwcet_1e9 - 227493.723460) < 1e-2
    assert f.independent and abs(f.runs_z + 0.252008) < 1e-5


def test_evt_runs_gate_rejects_trend():
    from twig import evt
    ramp = [100000.0 + 500 * i + (i % 3) * 50 for i in range(40)]
    assert not evt.fit(ramp, 140000.0).independent


def test_evt_study_two_layer_ground_truth():
    from twig import evt_study
    r = evt_study.study(runs=40, windows=300, seed=3)
    assert r["_meta"]["kind"].startswith("SIMULATION")
    risky, safe, heavy = r["risky"], r["safe"], r["heavy_tail"]
    assert risky["should_roll_back"] and not safe["should_roll_back"]
    assert risky["rollbacks"] >= 0.9 * 40                     # detected (any layer)
    assert risky["rollback_before_first_miss"] >= 0.3 * 40    # often before any miss (predictive)
    assert safe["rollbacks_without_any_miss"] <= 2            # few false rollbacks
    # Known limitation (docs/STATISTICAL_VALIDATION.md): sporadic heavy-tail
    # misses are caught only by the miss budget, ~half the runs within 300
    # windows. The predictive layer correctly stands down instead of acting.
    assert heavy["should_roll_back"] and heavy["rollbacks"] >= 0.25 * 40
    assert heavy["predictive_standdown_rate"] > 0.3
    lo, hi = risky["rollback_rate_ci95"]
    assert 0 <= lo <= hi <= 1


# --- hash-chained ledger ---
def test_ledger_valid_and_head():
    from twig import ledger
    lines = ledger.chain(['"t":1,"ev":"ledger","alg":"sha256-chain","pid":7',
                          '"t":2,"ev":"set","key":"filter","value":1',
                          '"t":3,"ev":"rollback_applied","key":"filter"'])
    r = ledger.verify(lines)
    assert r["ok"] and r["events"] == 3 and r["chains"] == 1
    assert not ledger.verify(lines[:2], head=r["head"])["ok"]


def test_ledger_detects_edit_delete_reorder():
    from twig import ledger
    lines = ledger.chain(['"t":1,"ev":"ledger","pid":7', '"t":2,"ev":"a"', '"t":3,"ev":"b"', '"t":4,"ev":"c"'])
    edited = list(lines); edited[2] = edited[2].replace('"b"', '"x"')
    assert ledger.verify(edited)["line"] == 3
    assert ledger.verify(lines[:1] + lines[2:])["line"] == 2
    assert ledger.verify([lines[0], lines[2], lines[1], lines[3]])["line"] == 2


def test_ledger_matches_c_chain():
    # twigd's ev(): h = sha256(prev_hex + prefix); first prev = 64 zeros
    import hashlib
    from twig import ledger
    p = '{"t":5,"ev":"ledger","alg":"sha256-chain","pid":1'
    assert ledger.chain([p[1:]])[0] == p + ',"h":"' + hashlib.sha256(("0" * 64 + p).encode()).hexdigest() + '"}'


# --- p-values are never reported as 0 ---
def test_p_values_never_zero_and_formatted_honestly():
    import twig_analyze as ta
    t, p = ta.paired_t([-50.0 + 0.001 * i for i in range(30)])     # enormous t: 1 - cdf would cancel to 0
    assert 0 < p <= 1e-100 and abs(t) > 1e4
    assert ta.paired_t([-1.0] * 10)[1] == ta.P_FLOOR                # zero variance: the floor, not 0
    assert ta.msprt_pvalue([-1.0] * 10) == ta.P_FLOOR
    assert ta.msprt_pvalue([-5.0 + 0.01 * i for i in range(200)]) > 0
    assert ta.fmt_p(ta.P_FLOOR) == "< 1e-300" and ta.fmt_p(0.0) == "< 1e-300"
    assert ta.fmt_p(3e-7) == "3.0e-07" and ta.fmt_p(0.0312) == "0.0312" and ta.fmt_p(None) == "–"
    # the moderate case agrees with the textbook value: t=2.262, df=9 -> p=0.05
    d = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
    s = ta.sd(d)
    shifted = [x - ta.mean(d) + 2.262 * s / 10 ** 0.5 for x in d]
    assert abs(ta.paired_t(shifted)[1] - 0.05) < 1e-3
