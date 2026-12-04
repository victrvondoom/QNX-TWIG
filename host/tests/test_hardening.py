"""Regression tests for the concurrency and security fixes
(docs/ENGINEERING_FINDINGS.md). Host-side only; simulated targets."""
import json
import os
import stat
import sys
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from test_system import finish, make, user  # noqa: E402
from twig import ledger  # noqa: E402
from twig.security import Identity  # noqa: E402
from twig.skills import Skill  # noqa: E402
from twig.store import Store  # noqa: E402
from twig.system import System  # noqa: E402
from twig.target import Target, TwigError  # noqa: E402
from twig.workflow import Ctx  # noqa: E402


# --- signing key ---------------------------------------------------------
def test_signing_key_is_a_0600_file_not_in_the_database(tmp_path):
    db = str(tmp_path / "t.db")
    st = Store(db)
    st.migrate()
    st.meta("hmac_key", "ab" * 32)                 # a key left by an older version
    S = System(db, devices={}, use_llm=False, memory_path=str(tmp_path / "m.json"),
               datasets_root=str(tmp_path / "ds"))
    assert S.store.meta("hmac_key") is None         # moved out of the DB
    kf = tmp_path / "grant.key"
    assert kf.read_text().strip() == "ab" * 32      # legacy grants stay valid
    assert stat.S_IMODE(kf.stat().st_mode) == 0o600
    g = S.identity.grant("research", "r1")
    assert S.identity.check(g)[0]
    os.chmod(kf, 0o644)
    try:
        Identity(S.store, S.journal)
        raise AssertionError("a world-readable key file must be refused")
    except PermissionError:
        pass


# --- stream tickets ------------------------------------------------------
def test_stream_ticket_is_single_use_and_expires():
    S, _ = make()
    u = user(S)
    t = S.identity.stream_ticket(u)
    assert S.identity.redeem_ticket(t)["name"] == "ana"
    assert S.identity.redeem_ticket(t) is None               # single use
    old = S.identity.stream_ticket(u, ttl=-1)
    assert S.identity.redeem_ticket(old) is None             # expired
    assert S.identity.redeem_ticket("tws_forged") is None
    assert S.store.one("SELECT COUNT(*) n FROM stream_tickets WHERE hash=?", (t,))["n"] == 0  # stored hashed


def test_http_stream_refuses_bearer_token_in_url_and_takes_a_ticket():
    from twig.server import serve
    S, _ = make()
    tok = S.identity.add_user("ana", ["approver"])
    httpd = serve(S, port=0)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def code(url, **kw):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, **kw), timeout=5) as x:
                return x.status, x
        except urllib.error.HTTPError as e:
            return e.code, None
    try:
        assert code(f"{base}/api/me?token={tok}")[0] == 401            # never from the URL
        assert code(f"{base}/api/stream?token={tok}")[0] == 401
        req = urllib.request.Request(base + "/api/stream-ticket", data=b"{}", method="POST",
                                     headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
        with urllib.request.urlopen(req) as x:
            ticket = json.load(x)["ticket"]
        c, resp = code(f"{base}/api/stream?ticket={ticket}")
        assert c == 200 and resp.headers["Content-Type"] == "text/event-stream"
        resp.close()
        assert code(f"{base}/api/stream?ticket={ticket}")[0] == 401  # reuse refused
    finally:
        httpd.shutdown()
        httpd.server_close()
        S.engine.stop()


# --- rate limit ----------------------------------------------------------
def test_rate_limit_is_persistent_across_processes(tmp_path):
    S, _ = make()
    other = Identity(Store(S.store.path), S.journal)      # e.g. a second server process
    assert all(S.identity.rate_ok("agent:x", 5) for _ in range(3))
    assert other.rate_ok("agent:x", 5) and other.rate_ok("agent:x", 5)
    assert not S.identity.rate_ok("agent:x", 5)            # the 6th in this minute, counted across both


# --- timeouts ------------------------------------------------------------
def test_write_timeout_cancels_marks_unknown_and_journals_late_completion():
    S, _ = make()
    release, effects = threading.Event(), []

    def slow(ctx, a):
        release.wait(5)
        if not ctx.cancel.is_set():
            effects.append("done")                         # the side effect a timeout must not let through
        return {"ok": True}
    S.registry.add(Skill("t.slow", "1.0", "test", {"type": "object"}, {"type": "object"}, slow,
                         write=True, timeout_s=0.2))
    S.identity.policy["agents"]["executor"].append("t.slow")
    g = S.identity.grant("executor", "r1")
    c = S.gateway.invoke(g, "t.slow", {}, Ctx(S, "r1", "t", "org", ["org"]), approved=True)
    assert not c.ok and c.unknown and "reconcile" in c.error
    release.set()
    for _ in range(50):
        if S.store.one("SELECT COUNT(*) n FROM journal WHERE kind='late_completion'")["n"]:
            break
        time.sleep(0.02)
    assert S.store.one("SELECT COUNT(*) n FROM journal WHERE kind='late_completion'")["n"] == 1
    assert effects == []                                   # cancelled before acting


# --- target abort --------------------------------------------------------
def test_abort_is_bound_to_the_experiment_id():
    S, sims = make()
    t = Target(sims["car-0"])
    from twig.target import Spec
    t.start(Spec(key="filter", control="ema", treatment="kalman", id="e1"))
    try:
        t.abort("e0")
        raise AssertionError("an abort for another experiment must be refused")
    except TwigError as e:
        assert "not the running one" in str(e)
    assert t.abort("e1")["ok"]
    assert sims["car-0"].events[-1]["state"] == "aborted"


# --- device leases -------------------------------------------------------
def test_write_steps_take_a_device_lease_and_a_second_run_waits():
    S, sims = make()
    u = user(S)
    a = S.engine.create("is kalman better than ema for filter?", u)["id"]
    b = S.engine.create("is kalman better than ema for filter?", u)["id"]
    ra = S.engine.drive(a, timeout=5, sleep=lambda x: None)
    S.engine.approve(ra["approvals"][0]["id"], u, True)
    S.engine.tick(a)                                        # run a starts its experiment and holds car-0
    assert S.store.one("SELECT run_id FROM leases WHERE device='car-0'")["run_id"] == a
    rb = S.engine.drive(b, timeout=5, sleep=lambda x: None)
    for ap in rb["approvals"]:
        if ap["state"] == "pending":
            S.engine.approve(ap["id"], u, True)
    S.engine.tick(b)
    assert S.store.one("SELECT COUNT(*) n FROM journal WHERE kind='lease_wait' AND run_id=?", (b,))["n"] >= 1
    assert sims["car-0"].starts == 1                       # b did not start a second experiment
    assert finish(S, a, u)["state"] == "succeeded"
    assert S.store.one("SELECT COUNT(*) n FROM leases WHERE run_id=?", (a,))["n"] == 0   # released
    S.store.x("UPDATE steps SET not_before=0 WHERE run_id=?", (b,))
    assert finish(S, b, u)["state"] == "succeeded" and sims["car-0"].starts == 2


# --- per-run concurrency -------------------------------------------------
def test_a_slow_run_does_not_block_another_run():
    S, sims = make(2)
    u = user(S)
    gate = threading.Event()
    real = sims["car-0"].__call__

    def slow(argv):
        if argv[-1] == "clients":
            gate.wait(5)
        return real(argv)
    S.devices["car-0"] = Target(slow)
    a = S.engine.create("show live status on car-0", u)["id"]
    b = S.engine.create("show live status on car-1", u)["id"]
    th = threading.Thread(target=lambda: S.engine.drive(a, timeout=10, sleep=lambda x: None))
    th.start()
    time.sleep(0.2)                                         # a is now stuck inside a step
    t0 = time.monotonic()
    rb = finish(S, b, u)
    assert rb["state"] == "succeeded" and time.monotonic() - t0 < 3
    gate.set()
    th.join(10)
    assert finish(S, a, u)["state"] == "succeeded"


# --- ledger anchors ------------------------------------------------------
def test_host_anchors_target_ledger_and_detects_truncation(tmp_path):
    S, sims = make()
    t = S.device("car-0")
    from twig.target import Spec
    t.start(Spec(key="filter", control="ema", treatment="kalman", id="e1"))
    for _ in range(4):
        t.status()
    anc = S.anchors("car-0")
    assert anc and S.store.one("SELECT COUNT(*) n FROM journal WHERE kind='ledger_anchor'")["n"] == len(anc)
    lines = sims["car-0"]._ledger()
    assert all(ledger.contains(lines, a["head"]) for a in anc)
    truncated = lines[:3]                                   # rewritten after the host saw the full log
    assert not all(ledger.contains(truncated, a["head"]) for a in anc)
    f = tmp_path / "events.jsonl"
    f.write_text("\n".join(truncated) + "\n")
    from twig.__main__ import main
    assert main(["verify", str(f), "--device", "car-0", "--db", S.store.path]) == 1
    f.write_text("\n".join(lines) + "\n")
    assert main(["verify", str(f), "--device", "car-0", "--db", S.store.path]) == 0
