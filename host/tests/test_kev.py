"""twig.kev: "why did the deadline miss", from traceprinter's text of a QNX kernel trace.

EVERY TRACE IN THIS FILE IS A SYNTHETIC FIXTURE, written by hand from the
line format in the QNX 8.0 documentation (traceprinter and System Analysis
Toolkit pages, cited in twig/kev.py and docs/KERNEL_TRACE.md). None of it was
captured on QNX, and the fixtures say so in their own header
(TRACE_SYSNAME:: synthetic-fixture). They test the parser and the
attribution arithmetic, not QNX behaviour. The one run of scenario T here is
on the Linux simulation build, where it must be INCONCLUSIVE.

The exception is the last test, marked REAL: it reads the committed QNX 8.0
evidence of scenario T (docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T), a
trace captured with tracelogger on a QNX 8.0 virtual machine. It pins the
real traceprinter line format, which the documented example did not show
(padded class and event fields, and d0..dN words after a user STR).
"""
import json
import os
import pathlib
import re

import pytest

from twig import bench, kev, ledger
from twig.scenarios import SCENARIOS, Evidence

ROOT = pathlib.Path(__file__).resolve().parents[2]
SIM = ROOT / "target" / "build" / "linux-sim"
MS = 1_000_000                       # the synthetic header says 1e9 cycles/s: one cycle is one ns

# ---------------------------------------------------------------- fixtures --
# Verbatim lines from the QNX 8.0 docs' traceprinter examples (header, CONTROL,
# PROCCREATE_NAME on indented lines, THREAD, KER_CALL/KER_EXIT, COMM, INT_*),
# plus the documented USREVENT forms (proactive tracing page).
DOC_EXAMPLE = """TRACEPRINTER version 1.02
 -- HEADER FILE INFORMATION --
       TRACE_FILE_NAME:: synthetic-fixture.kev
       TRACE_ENCODING:: 16 byte events
  TRACE_CYCLES_PER_SEC:: 736629000
         TRACE_CPU_NUM:: 1
         TRACE_SYSNAME:: synthetic-fixture
 -- KERNEL EVENTS --
t:0x4f81e320 CPU:00 CONTROL: BUFFER sequence = 33, num_events = 714
t:0x4f81e320 CPU:00 CONTROL :TIME msb:0x000037b0 lsb(offset):0x4f81e014
t:0x4f82017a CPU:00 PROCESS :PROCCREATE_NAME
                      ppid:0
                       pid:1
                      name:proc/boot/procnto-smp-instr
t:0x4f820f9a CPU:00 THREAD  :THCREATE      pid:1 tid:1
t:0x4f821358 CPU:00 THREAD  :THREADY       pid:1 tid:1
t:0x4f821787 CPU:00 THREAD  :THRECEIVE     pid:1 tid:2
t:0x4f854140 CPU:00 THREAD  :THRUNNING     pid:1511472 tid:1
t:0x4f854910 CPU:00 KER_EXIT:TRACE_EVENT/01 ret_val:0x00000000 empty:0x00000000
t:0x4f856aac CPU:00 KER_CALL:THREAD_DESTROY/47 tid:-1 status_p:0
t:0x4f8597d3 CPU:00 INT_ENTR:0x00000000 (0)       IP:0xf008433e
t:0x4f859a00 CPU:00 INT_EXIT:0x00000000 (0) inkernel:0x00000f01
t:0x4f85c6e3 CPU:00 COMM    :SND_PULSE_EXE scoid:0x40000002 pid:1
t:0x4f86e276 CPU:00 KER_CALL:MSG_SENDV/11 coid:0x00000000 msg:"" (0x00040116)
t:0x4f8737ee CPU:00 USREVENT:EVENT:12, d0:26 d1:1975
t:0x4f873cb0 CPU:00 USREVENT:EVENT:12 STR:"My Event"
t:0x4f8ff1a5 CPU:00 PROCESS :PROCDESTROY   ppid:426022 pid:1511472
"""

LOOP, LOAD, TWIGD = 4100, 4200, 4000


def _header(cps=10**9, cpus=2):
    return ["TRACEPRINTER version 1.02", " -- HEADER FILE INFORMATION --",
            "       TRACE_FILE_NAME:: synthetic-fixture.kev",
            f"  TRACE_CYCLES_PER_SEC:: {cps}", f"         TRACE_CPU_NUM:: {cpus}",
            "         TRACE_SYSNAME:: synthetic-fixture", " -- KERNEL EVENTS --"]


def _ev(t, cpu, text):
    return f"t:0x{t & 0xffffffff:08x} CPU:{cpu:02d} {text}"


def _th(state, pid, tid, prio=None):
    return f"THREAD  :{('TH' + state).ljust(14)}pid:{pid} tid:{tid}" + (f" priority:{prio} policy:1" if prio else "")


def _usr(code, text):
    return f'USREVENT:EVENT:{code} STR:"{text}"'


def _miss(dur, win=12, cyc=7, gen=5):
    return _usr(410, f"twig miss app=ecu_thermal win={win} cyc={cyc} gen={gen} dur_ns={dur} "
                     f"budget_ns=2000000 prio=40")


def preemption_trace(base=0, rollback=None, prio=True):
    """CPU 0: the loop (pid 4100, prio 40) starts a cycle at 1.0 ms, is preempted
    by twigload (pid 4200, prio 60) from 1.5 to 4.6 ms and by twigd from 5.0 to
    5.2 ms, and ends the cycle at 5.5 ms: 4.5 ms against a 2 ms budget, of which
    the loop itself ran 1.19 ms. CPU 1: twigd writes the rollback marker."""
    p = (lambda x: x) if prio else (lambda x: None)
    b = base
    ev = [_ev(b + 100, 1, "PROCESS :PROCCREATE_NAME"), "                      ppid:4000",
          f"                       pid:{LOAD}", "                      name:/tmp/twigbench/bin/twigload",
          _ev(b + 200, 1, f"PROCESS :PROCCREATE_NAME ppid:1 pid:{LOOP} name:/tmp/twigbench/bin/ecu_thermal"),
          _ev(b + 1 * MS, 0, _th("RUNNING", LOOP, 1, p(40))),
          _ev(b + 1 * MS + 50, 1, _th("RUNNING", 1, 2, p(0))),
          _ev(b + 1_500_000, 0, _th("READY", LOOP, 1, p(40))),
          _ev(b + 1_500_010, 0, _th("RUNNING", LOAD, 1, p(60))),
          _ev(b + 2 * MS, 0, "INT_ENTR:0x00000000 (0)       IP:0xf008433e"),
          _ev(b + 2 * MS + 500, 0, "INT_EXIT:0x00000000 (0) inkernel:0x00000f01"),
          _ev(b + 4_600_000, 0, _th("NANOSLEEP", LOAD, 1, p(60))),
          _ev(b + 4_600_010, 0, _th("RUNNING", LOOP, 1, p(40))),
          _ev(b + 5 * MS, 0, _th("READY", LOOP, 1, p(40))),
          _ev(b + 5 * MS + 10, 0, _th("RUNNING", TWIGD, 1, p(40))),
          _ev(b + 5_200_000, 0, _th("RECEIVE", TWIGD, 1, p(10))),
          _ev(b + 5_200_010, 0, _th("RUNNING", LOOP, 1, p(40))),
          _ev(b + 5_400_000, 0, "KER_CALL:MSG_SENDV/11 coid:0x00000003 msg:\"\" (0x00000000)"),
          _ev(b + 5_400_400, 0, "KER_EXIT:MSG_SENDV/11 status:0x00000000 rmsg:\"\" (0x00000000)"),
          _ev(b + 5_500_000, 0, _miss(4_500_000)),
          _ev(b + 5_600_000, 0, _th("NANOSLEEP", LOOP, 1, p(40))),
          _ev(b + 5_600_010, 0, _th("RUNNING", 1, 1, p(0))),
          _ev(b + 5_900_000, 1, _th("RUNNING", TWIGD, 1, p(40)))]
    if rollback:
        ev.append(_ev(b + 6 * MS, 1, _usr(411, rollback)))
    ev.append(_ev(b + 6_100_000, 1, _th("RECEIVE", TWIGD, 1, p(10))))
    return _header() + ev


def _ledger():
    """A ledger (same chain rule as twigd) with the window of the missed cycle
    and the rollback it led to."""
    lines = ledger.chain([
        '"t":1,"seq":0,"ev":"ledger","alg":"sha256-chain","pid":4000',
        '"t":2,"seq":1,"ev":"twigd_start","platform":"qnx","version":"0.2.0"',
        '"t":3,"seq":2,"ev":"set","key":"ctl","value":1,"gen":5',
        '"t":4,"seq":3,"ev":"window","app":"ecu_thermal","id":12,"gen":5,"cycles":7,"misses":1,'
        '"max_ns":4500000,"p99_ns":4500000,"t_start":1',
        '"t":5,"seq":4,"ev":"rollback","app":"ecu_thermal","key":"ctl","from":1,"to":0,"mode":"warmup"'])
    return lines, [json.loads(l) for l in lines]


def _rb_marker(evs, h=None):
    rb = evs[4]
    return (f"twig rollback app=ecu_thermal key=ctl from=1 to=0 mode=warmup win=12 gen=5 "
            f"seq={rb['seq']} h={(h or rb['h'])[:16]}")


# ------------------------------------------------------------------- tests --
def test_documented_traceprinter_lines_parse_with_nothing_ignored():
    tr = kev.parse(DOC_EXAMPLE.splitlines())
    assert tr.cps == 736629000 and tr.header["TRACE_CPU_NUM"] == "1"
    assert tr.ignored == 0, tr.ignored_examples
    assert tr.names[1] == "procnto-smp-instr"                       # multi-line PROCCREATE_NAME
    assert tr.states[(1, 1)] == [(tr.states[(1, 1)][0][0], "CREATE"), (tr.states[(1, 1)][1][0], "READY")]
    assert [u[2:] for u in tr.user] == [(12, "My Event")]           # the d0/d1 simple event is not a string
    assert [k[2] for k in tr.kercalls] == ["THREAD_DESTROY", "MSG_SENDV"]
    assert tr.interrupts[0] and tr.interrupts[0][0][1] - tr.interrupts[0][0][0] == 0x4f859a00 - 0x4f8597d3
    assert tr.first_t >> 32 == 0x37b0                               # CONTROL :TIME gave the high 32 bits
    assert kev.markers(tr) == []                                    # code 12 is not a TWIG marker


def test_a_preempted_cycle_is_attributed_to_the_thread_that_ran_while_the_loop_was_ready():
    res = kev.analyze(preemption_trace())
    assert res["trace"]["ignored_lines"] == 0 and res["trace"]["twig_markers"] == 1
    (m,) = res["misses"]
    assert (m["app"], m["win"], m["cyc"], m["gen"], m["cpu"]) == ("ecu_thermal", 12, 7, 5, 0)
    assert m["coverage"] == 1.0 and m["excess_ns"] == 2_500_000
    assert m["loop"] == {"pid": LOOP, "tid": 1, "name": "ecu_thermal", "thread": None, "prio": 40}
    # a thread runs from its THRUNNING to the next THRUNNING on that CPU:
    # the loop 1.0-1.50001, 4.60001-5.00001 and 5.20001-5.5 ms
    assert m["loop_running_ns"] == 500_010 + 400_000 + 299_990
    assert m["loop_states_ns"] == {"READY": 3_100_010 + 200_010}
    top, second = m["others"][:2]
    assert (top["pid"], top["name"], top["prio"], top["ran_ns"]) == (LOAD, "twigload", 60, 3_100_000)
    assert top["ran_while_loop_ready_ns"] == 3_100_000 and top["share_of_cycle"] == 0.689
    assert (second["pid"], second["ran_ns"], second["ran_while_loop_ready_ns"]) == (TWIGD, 200_000, 200_000)
    assert m["interrupts_ns"] == 500 and m["loop_kernel_calls"] == {"MSG_SENDV": 1}
    c = m["cause"]
    assert c["kind"] == "preemption" and c["culprit"] == {"pid": LOAD, "tid": 1, "name": "twigload", "prio": 60}
    assert c["text"] == ("pid 4200 (twigload) tid 1 prio 60 ran 3.10 ms of the 4.50 ms cycle "
                         "(budget 2.00 ms) while the loop (prio 40) was ready")
    assert "root cause: pid 4200 (twigload)" in res["summary"]


def test_names_from_the_scenario_and_fast_mode_without_priorities():
    # fast mode: thread events carry pid and tid only, so priorities are unknown,
    # except the loop's own, which its marker carries
    res = kev.analyze(preemption_trace(prio=False), names={LOAD: "load-from-pids-txt"})
    m = res["misses"][0]
    assert m["loop"]["prio"] == 40 and m["others"][0]["prio"] is None
    assert m["cause"]["text"].startswith("pid 4200 (load-from-pids-txt) tid 1 prio unknown ran 3.10 ms")


def test_overrun_blocked_and_uncovered_cycles():
    h = _header()
    own = h + [_ev(1 * MS, 0, _th("RUNNING", LOOP, 1, 40)), _ev(4 * MS, 0, _miss(3 * MS))]
    m = kev.analyze(own)["misses"][0]
    assert m["cause"]["kind"] == "overrun" and "itself ran 3.00 ms" in m["cause"]["text"]
    ipc = h + [_ev(1 * MS, 0, _th("RUNNING", LOOP, 1, 40)), _ev(1_200_000, 0, _th("REPLY", LOOP, 1, 40)),
               _ev(1_200_010, 0, _th("RUNNING", 1, 1, 0)), _ev(3_900_000, 0, _th("READY", LOOP, 1, 40)),
               _ev(3_900_010, 0, _th("RUNNING", LOOP, 1, 40)), _ev(4 * MS, 0, _miss(3 * MS))]
    m = kev.analyze(ipc)["misses"][0]
    assert m["cause"]["kind"] == "blocked" and m["cause"]["state"] == "REPLY"
    assert "blocked in IPC (REPLY) for 2.70 ms" in m["cause"]["text"]
    late = h + [_ev(3_500_000, 0, _th("RUNNING", LOOP, 1, 40)), _ev(4 * MS, 0, _miss(3 * MS))]
    m = kev.analyze(late)["misses"][0]                    # the trace starts in the middle of the cycle
    assert m["cause"]["kind"] == "undetermined" and "covers only 17 %" in m["cause"]["text"]
    none = h + [_ev(4 * MS, 0, _miss(3 * MS))]
    assert kev.analyze(none)["misses"][0]["cause"]["kind"] == "undetermined"
    nohdr = [l for l in own if "CYCLES_PER_SEC" not in l]
    assert "TRACE_CYCLES_PER_SEC" in kev.analyze(nohdr)["misses"][0]["cause"]["text"]


def test_junk_lines_are_counted_and_ignored_and_change_nothing():
    clean = kev.analyze(preemption_trace())
    junk = ["garbage", "t:0xZZZZ CPU:00 THREAD  :THRUNNING pid:1 tid:1", "CPU:00 THREAD :THRUNNING",
            "t:0x00000010 CPU:00 ???", "\x00\x01binary", "t:0x00100000 CPU:00 THREAD  :THRUNNING pid:x tid:",
            _ev(5_550_000, 0, _usr(410, "hello world")),                   # TWIG code, not a TWIG string
            _ev(5_550_000, 0, _usr(77, "twig miss app=other win=1 dur_ns=9"))]   # TWIG string, foreign code
    lines = preemption_trace()
    noisy = lines[:14] + junk[:5] + lines[14:] + junk[5:]
    res = kev.analyze(noisy)
    assert res["trace"]["ignored_lines"] == 6                       # the five, and the thread event without a pid
    assert len(res["trace"]["ignored_examples"]) == 5
    assert res["misses"][0]["cause"] == clean["misses"][0]["cause"]
    assert res["trace"]["twig_markers"] == 1
    assert kev.analyze([])["summary"] == "no trace events in this file"
    assert kev.analyze(_header())["misses"] == []


def test_32_bit_timestamps_that_wrap_are_unwrapped():
    base = (1 << 32) - 2 * MS                      # the cycle starts 2 ms before the low 32 bits wrap
    res = kev.analyze(preemption_trace(base=base))
    m = res["misses"][0]
    assert m["cause"]["kind"] == "preemption" and m["others"][0]["ran_ns"] == 3_100_000
    assert m["loop_running_ns"] == 1_200_000 and m["coverage"] == 1.0


def test_markers_are_tied_to_the_ledger_by_seq_and_hash():
    lines, evs = _ledger()
    chk = ledger.verify(lines)
    res = kev.analyze(preemption_trace(rollback=_rb_marker(evs)), evs, chk)
    lg = res["misses"][0]["ledger"]
    assert lg["window"] == {"seq": 3, "h": evs[3]["h"][:16], "misses": 1, "max_ns": 4_500_000}
    assert lg["consistent"] and lg["next_rollback"] == {"seq": 4, "key": "ctl", "mode": "warmup", "h": evs[4]["h"][:16]}
    (rb,) = res["rollbacks"]
    assert (rb["kind"], rb["key"], rb["mode"], rb["seq"]) == ("rollback", "ctl", "warmup", 4)
    assert rb["ledger"] == {"match": True, "seq": 4, "h": evs[4]["h"][:16], "ev": "rollback"}
    md = kev.markdown(res)
    assert "hash chain verifies" in md and "ledger line matches" in md and "| pid 4200 (twigload) tid 1 | 60 |" in md
    # a marker naming a line that is not in this ledger (another run, or an edited ledger)
    bad = kev.analyze(preemption_trace(rollback=_rb_marker(evs, h="f" * 64)), evs, chk)["rollbacks"][0]["ledger"]
    assert bad["match"] is False and "no rollback line with seq 4" in bad["note"]
    other = [dict(e, id=99) if e.get("ev") == "window" else e for e in evs]
    assert kev.analyze(preemption_trace(), other)["misses"][0]["ledger"]["window"] is None


def test_the_c_marker_format_is_the_one_the_parser_reads():
    """target/include/twig/trace.h is the contract; target/tests/unit_test.c
    checks the C side prints exactly these strings."""
    h = (ROOT / "target/include/twig/trace.h").read_text()
    codes = dict(re.findall(r"#define TWIG_TRACE_(MISS|ROLLBACK|APPLIED)\s+(\d+)", h))
    assert {k: int(v) for k, v in codes.items()} == {"MISS": kev.MISS, "ROLLBACK": kev.ROLLBACK, "APPLIED": kev.APPLIED}
    fmt = {k: re.sub(r"%ll([ud])|%u", "%d", v) for k, v in
           re.findall(r'#define TWIG_TRACE_FMT_(\w+) \\\n\s*"([^"]+)"', h)}
    miss = fmt["MISS"] % ("ecu_thermal", 12, 7, 5, 6213000, 2000000, 40)
    assert miss == "twig miss app=ecu_thermal win=12 cyc=7 gen=5 dur_ns=6213000 budget_ns=2000000 prio=40"
    rb = fmt["ROLLBACK"] % ("ecu_thermal", "ctl", 1, 0, "warmup", 12, 5, 311, "0123456789abcdef" * 4)
    ap = fmt["APPLIED"] % ("ecu_thermal", 6, 21500, 316, "fedcba9876543210ff")
    tr = kev.parse(_header() + [_ev(10, 0, _usr(410, miss)), _ev(20, 1, _usr(411, rb)), _ev(30, 1, _usr(412, ap))])
    got = kev.markers(tr)
    assert [g["kind"] for g in got] == ["miss", "rollback", "applied"]
    assert {k: got[0][k] for k in ("app", "win", "cyc", "gen", "dur_ns", "budget_ns", "prio")} == {
        "app": "ecu_thermal", "win": 12, "cyc": 7, "gen": 5, "dur_ns": 6213000, "budget_ns": 2000000, "prio": 40}
    assert (got[1]["seq"], got[1]["h"], got[1]["from"], got[1]["mode"]) == (311, "0123456789abcdef", 1, "warmup")
    assert (got[2]["latency_us"], got[2]["h"]) == (21500, "fedcba9876543210")


def test_cli_why(tmp_path, capsys):
    lines, evs = _ledger()
    (tmp_path / "trace.txt").write_text("\n".join(preemption_trace(rollback=_rb_marker(evs))) + "\n")
    (tmp_path / "events.jsonl").write_text("\n".join(lines) + "\n")
    (tmp_path / "pids.txt").write_text(f"{TWIGD} twigd\n{LOOP} ecu_thermal\n")
    assert kev.main([str(tmp_path / "trace.txt"), "--events", str(tmp_path / "events.jsonl"),
                     "--names", str(tmp_path / "pids.txt"), "--markdown"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# Why did the deadline miss?") and "root cause (preemption)" in out
    assert kev.main([str(tmp_path / "trace.txt")]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["misses"][0]["others"][1]["name"] is None            # twigd's name came only from pids.txt
    from twig.__main__ import main as twig_main
    assert twig_main(["why", str(tmp_path / "trace.txt"), "--markdown"]) == 0
    assert "pid 4200 (twigload)" in capsys.readouterr().out


def _t_evidence(platform, trace=None, files=None):
    _, evs = _ledger()
    evs[1]["platform"] = platform
    return Evidence(evs, None, {}, files or {}, {"ok": True}, trace)


def test_scenario_t_needs_a_qnx_trace_and_judges_one():
    t = SCENARIOS["T"]
    for p in ("linux-sim", "unknown"):
        v = bench.judge(t, _t_evidence(p))
        assert v["verdict"] == "INCONCLUSIVE", v
        trace_crit = [c for c in v["criteria"] if c["criterion"] not in ("feature protected", "ledger verifies")]
        assert all(c["ok"] is None and "needs QNX" in c["evidence"] for c in trace_crit), trace_crit
    # twigd says qnx but no trace came back: that is a failure of T, not a pass
    v = bench.judge(t, _t_evidence("qnx", files={"trace.out": "skipped: no tracelogger"}))
    assert v["verdict"] == "FAIL" and "no tracelogger" in v["criteria"][1]["evidence"]
    # the criteria themselves, on a SYNTHETIC trace analysed as if it had come back
    lines, evs = _ledger()
    res = kev.analyze(preemption_trace(rollback=_rb_marker(evs)), evs, ledger.verify(lines))
    v = bench.judge(t, _t_evidence("qnx", res))
    by = {c["criterion"]: c for c in v["criteria"]}
    assert by["kernel trace captured"]["ok"] and by["misses attributed from the trace"]["ok"]
    assert by["the interference process is named as the cause"]["ok"]
    assert by["trace markers match the ledger"]["ok"]
    bad = kev.analyze(preemption_trace(rollback=_rb_marker(evs, h="0" * 64)), evs)
    assert bench.judge(t, _t_evidence("qnx", bad))["verdict"] == "FAIL"


@pytest.mark.skipif(not (SIM / "twigd").exists(), reason="linux-sim build missing (make -C target PLATFORM=linux-sim)")
def test_scenario_t_is_inconclusive_on_the_linux_simulation(tmp_path):
    res = bench.run(["T"], platform="linux-sim", out=tmp_path, log=lambda *a: None)
    v = res["scenarios"][0]
    assert res["platform"] == "linux-sim" and v["verdict"] != "PASS", v
    trace_crit = [c for c in v["criteria"] if c["criterion"] not in ("feature protected", "ledger verifies")]
    assert all(c["ok"] is None and "needs QNX" in c["evidence"] for c in trace_crit), trace_crit
    assert not (tmp_path / "T" / "trace.kev").exists() and not (tmp_path / "T" / "trace.txt").exists()
    assert "skipped: no kernel trace here" in (tmp_path / "T" / "trace.out").read_text()
    assert "twigload" in (tmp_path / "T" / "pids.txt").read_text()


FAKE_TRACELOGGER = """#!/bin/sh
# STAND-IN for QNX's tracelogger (test only): writes a placeholder .kev
while [ $# -gt 0 ]; do [ "$1" = -f ] && F="$2"; shift; done
echo "not a real kev" > "$F"
"""
FAKE_TRACEPRINTER = """#!/bin/sh
# STAND-IN for QNX's traceprinter (test only): prints the synthetic fixture
while [ $# -gt 0 ]; do [ "$1" = -o ] && O="$2"; shift; done
cp "$(dirname "$0")/fixture.txt" "$O"
"""


@pytest.mark.skipif(not (SIM / "twigd").exists(), reason="linux-sim build missing (make -C target PLATFORM=linux-sim)")
def test_scenario_t_script_runs_its_trace_path_but_a_simulation_never_passes(tmp_path, monkeypatch):
    """The script's QNX branch, run with stand-ins for uname, tracelogger and
    traceprinter that hand back a SYNTHETIC trace: the files flow end to end
    (trace.kev, trace.txt, why.json), yet the trace criteria stay
    INCONCLUSIVE because twigd itself reports linux-sim."""
    fake = tmp_path / "fakebin"
    fake.mkdir()
    for name, body in (("tracelogger", FAKE_TRACELOGGER), ("traceprinter", FAKE_TRACEPRINTER),
                       ("uname", '#!/bin/sh\n[ "${1:-}" = -s ] && echo QNX || echo "QNX stand-in (test)"\n')):
        (fake / name).write_text(body)
        (fake / name).chmod(0o755)
    (fake / "fixture.txt").write_text("\n".join(preemption_trace()) + "\n")
    monkeypatch.setenv("PATH", f"{fake}:{os.environ['PATH']}")
    res = bench.run(["T"], platform="linux-sim", out=tmp_path / "out", log=lambda *a: None)
    d = tmp_path / "out" / "T"
    assert (d / "trace.kev").exists() and (d / "trace.txt").exists() and (d / "why.md").exists()
    assert "traceprinter:" in (d / "trace.out").read_text()
    why = json.loads((d / "why.json").read_text())
    assert why["misses"][0]["cause"]["kind"] == "preemption"
    v = res["scenarios"][0]
    assert v["platform"] == "linux-sim" and v["verdict"] != "PASS"
    trace_crit = [c for c in v["criteria"] if c["criterion"] not in ("feature protected", "ledger verifies")]
    assert all(c["ok"] is None and "needs QNX" in c["evidence"] for c in trace_crit), trace_crit


REAL_T = ROOT / "docs" / "evidence" / "qnx" / "twigbench-qnx-x86_64-qemu-T" / "T"


@pytest.mark.skipif(not (REAL_T / "trace.txt.gz").exists(), reason="committed QNX evidence of scenario T not present")
def test_REAL_qnx_trace_markers_parse_and_the_miss_is_attributed_to_the_interference():
    # the real line: t:0x... CPU:00 USREVENT        :EVENT:410          STR:"twig miss ...", d0:0x... d1:0x...
    events = [json.loads(l) for l in (REAL_T / "events.jsonl").read_text().splitlines()]
    lv = ledger.verify((REAL_T / "events.jsonl").read_text().splitlines())
    with kev.open_text(REAL_T / "trace.txt.gz") as f:
        r = kev.analyze(f, events, lv, kev.read_names(REAL_T / "pids.txt"))
    assert len(r["misses"]) == 1
    m = r["misses"][0]
    top = m["others"][0]
    assert top["name"] == "twigload" and top["prio"] == 60
    assert abs(top["ran_while_loop_ready_ns"] / 1e6 - 3.02) < 0.01   # of the 4.31 ms cycle
    assert m["loop"]["name"] == "ecu_thermal" and m["loop"]["prio"] == 40
    assert [x["ledger"]["match"] for x in r["rollbacks"]] == [True, True, True]
    v = bench.judge(SCENARIOS["T"], bench.collect(REAL_T))
    assert v["platform"] == "qnx" and v["verdict"] == "PASS"
