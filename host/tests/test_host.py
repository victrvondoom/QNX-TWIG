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
