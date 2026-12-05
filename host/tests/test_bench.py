"""TwigBench: scenario definitions, evidence collection and judging. The
integration test runs scenario A on the Linux simulation build if present;
it proves the pipeline, never QNX behaviour."""
import json
import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from twig import bench, ledger  # noqa: E402
from twig.scenarios import SCENARIOS, Evidence, Scenario, c_ledger  # noqa: E402

SIM = pathlib.Path(__file__).resolve().parents[2] / "target" / "build" / "linux-sim"


def test_every_scenario_is_complete_and_its_script_parses(tmp_path):
    assert {"A", "B", "C", "D", "E", "F", "G", "H", "I", "J"} <= set(SCENARIOS)
    for sid, sc in SCENARIOS.items():
        assert sc.title and sc.purpose and sc.expected and sc.criteria, sid
        p = tmp_path / f"{sid}.sh"
        p.write_text(sc.script())
        r = subprocess.run(["sh", "-n", str(p)], capture_output=True, text=True)
        assert r.returncode == 0, (sid, r.stderr)
        assert '"$B/twigd" -o "$O/events.jsonl"' in sc.script()     # the ledger is always recorded


def _chain(bodies):
    return ledger.chain([f'"seq":{i},' + b for i, b in enumerate(bodies)])


def test_collect_reads_the_ledger_and_checks_the_anchor(tmp_path):
    lines = _chain(['"t":1,"ev":"ledger","alg":"sha256-chain","pid":7',
                    '"t":2,"ev":"twigd_start","platform":"linux-sim","version":"0.2.0"',
                    '"t":3,"ev":"window","app":"ecu_thermal","cycles":20,"misses":0,"max_ns":900,"p99_ns":800'])
    (tmp_path / "events.jsonl").write_text("\n".join(lines) + "\n")
    head = json.loads(lines[-1])["h"]
    (tmp_path / "final_status.json").write_text(json.dumps({"ok": True, "ledger": {"seq": 2, "head": head}}))
    e = bench.collect(tmp_path)
    assert e.ledger["ok"] and e.ledger["anchored"] and c_ledger(e)[0]
    # the anchor names a line that is not in this log: rewritten afterwards
    (tmp_path / "final_status.json").write_text(json.dumps({"ok": True, "ledger": {"seq": 2, "head": "0" * 64}}))
    assert not c_ledger(bench.collect(tmp_path))[0]
    # an edited line breaks the chain
    (tmp_path / "events.jsonl").write_text("\n".join([lines[0], lines[1].replace("linux-sim", "qnx"), lines[2]]))
    assert not c_ledger(bench.collect(tmp_path))[0]


def test_judge_verdicts_and_platform_label():
    ev = Evidence([{"ev": "twigd_start", "platform": "linux-sim"}], None, {}, {}, {"ok": True})
    mk = lambda crit: Scenario("Z", "t", "p", "e", "", 1, crit)  # noqa: E731
    assert bench.judge(mk([("a", lambda e: (True, ""))]), ev)["verdict"] == "PASS"
    assert bench.judge(mk([("a", lambda e: (True, "")), ("b", lambda e: (None, "not reproduced"))]), ev)["verdict"] \
        == "INCONCLUSIVE"
    assert bench.judge(mk([("a", lambda e: (None, "")), ("b", lambda e: (False, ""))]), ev)["verdict"] == "FAIL"
    v = bench.judge(mk([("boom", lambda e: 1 / 0)]), ev)
    assert v["verdict"] == "FAIL" and "criterion error" in v["criteria"][0]["evidence"]
    assert v["platform"] == "linux-sim"
    # no twigd_start: never guessed, never "qnx"
    assert bench.judge(mk([("a", lambda e: (True, ""))]), Evidence([], None, {}, {}))["platform"] == "unknown"


@pytest.mark.skipif(not (SIM / "twigd").exists(), reason="linux-sim build missing (make -C target PLATFORM=linux-sim)")
def test_scenario_a_runs_end_to_end_on_the_linux_simulation(tmp_path):
    res = bench.run(["A"], platform="linux-sim", out=tmp_path, log=lambda *a: None)
    assert res["simulation"] and res["platform"] == "linux-sim" and "Not QNX evidence" in res["note"]
    v = res["scenarios"][0]
    # Pipeline and logic must pass. Only the timing criterion may fail, and only
    # because a shared CI runner can preempt the loop past its 2 ms budget.
    timing = {"no deadline misses at baseline"}
    failed = [c for c in v["criteria"] if c["ok"] is not True and c["criterion"] not in timing]
    assert not failed, failed
    assert (tmp_path / "summary.md").read_text().count("SIMULATION") >= 1


def test_scenario_i_judges_pickup_by_generation_not_by_machine_speed():
    """Scenario I failed on a fast CI runner: 300 flips in 174 ms coalesced into
    19 safe-point changes, under an old 'at least 20' threshold, although every
    cycle after the last flip ran the final generation. The criterion now
    checks that property, and still fails an application that keeps a stale view."""
    from twig.scenarios import _i_picked_up
    ms = 1_000_000
    sets = [{"ev": "set", "key": "fan_curve", "gen": 3 + i, "t": 1000 * ms + i * ms // 2} for i in range(300)]
    last = sets[-1]

    def ev(n_changes, gens_after):
        wins = [{"ev": "window", "app": "ecu_thermal", "gen": 2, "t_start": 900 * ms}] + [
            {"ev": "window", "app": "ecu_thermal", "gen": g, "t_start": last["t"] + (k + 1) * 200 * ms}
            for k, g in enumerate(gens_after)]
        return Evidence(sets + wins, {"safe_point_changes": n_changes}, {}, {})
    ok, why = _i_picked_up(ev(19, [last["gen"]] * 5))           # fast machine, coalesced: correct
    assert ok is True and "19 safe-point changes" in why
    assert _i_picked_up(ev(19, [last["gen"] - 2] * 5))[0] is False          # stale view after the last flip
    assert _i_picked_up(ev(2, [last["gen"]] * 5))[0] is False               # flips never picked up mid-run
    assert _i_picked_up(ev(19, []))[0] is None                              # not observed: inconclusive
