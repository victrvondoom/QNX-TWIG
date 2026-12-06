"""Three pages, one gate: the landing page and sign-in are public, the console
page is static, and the API (not the page) decides who sees data."""
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from twig import cast  # noqa: E402
from twig.server import PAGES, serve  # noqa: E402
from twig.sim import SimTwigd  # noqa: E402
from twig.system import System  # noqa: E402
from twig.target import Target  # noqa: E402
from twig.workflow import procedure  # noqa: E402


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


def get(base, path, token=None):
    req = urllib.request.Request(base + path, headers={"Authorization": "Bearer " + token} if token else {})
    try:
        with urllib.request.build_opener(NoRedirect).open(req) as x:
            return x.status, x.headers, x.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def test_procedure_shapes_match_the_engine_and_carry_no_arguments():
    ps = {p["kind"]: p for p in cast.procedures()}
    assert set(ps) == {"experiment", "rollout", "investigate", "reproduce"}
    for kind, p in ps.items():
        _title, example, slots = cast.PROCEDURE_KINDS[kind]
        real = procedure(kind, example, dict(slots), list(cast.FLEET), None)
        assert [s["id"] for s in p["steps"]] == [s["id"] for s in real]
        assert [s["agent"] for s in p["steps"]] == [s["agent"] for s in real]
        assert all(set(s) == {"id", "agent", "role", "skill", "deps", "approval", "target", "changes_target", "standby", "judge", "gate"}
                   for s in p["steps"])
        # every step that changes a target needs an approver, except the automatic revert held in standby
        assert all(s["approval"] or s["standby"] for s in p["steps"] if s["changes_target"]), kind
    exp = {s["id"]: s for s in ps["experiment"]["steps"]}
    # the rule, read from the real procedure: the planner proposes, a person approves the start,
    # the target is reached only by the approved step and catalogue reads, the verifier judges
    assert exp["start"]["approval"] and exp["start"]["target"] and not exp["plan"]["target"]
    assert [s["id"] for s in ps["experiment"]["steps"] if s["approval"]] == ["start"]
    assert exp["analyze"]["judge"] and exp["analyze"]["agent"] == "verifier"
    ro = {s["id"]: s for s in ps["rollout"]["steps"]}
    assert ro["gate"]["gate"] == "$evidence.state=PROVEN"
    assert [s for s in ro if s.startswith("stage")] == ["stage1", "stage25", "stage100"] and all(ro[s]["approval"] for s in ("stage1", "stage25", "stage100"))
    assert ro["revert"]["standby"] and ro["revert"]["changes_target"] and not ro["revert"]["approval"]
    assert exp["catalog"]["target"] and not exp["catalog"]["changes_target"] and exp["acquire"]["target"]
    text = json.dumps(ps)
    assert not any(f'"{d}"' in text for d in cast.FLEET)      # placeholders never leave the server


def test_pages_routes_and_the_api_gate():
    d = tempfile.mkdtemp()
    S = System(os.path.join(d, "t.db"), devices={"car-0": Target(SimTwigd(seed=1))}, use_llm=False,
               memory_path=os.path.join(d, "m.json"), datasets_root=os.path.join(d, "ds"))
    tok = S.identity.add_user("ana", ["approver"])
    httpd = serve(S, port=0)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        marks = {"/": b'id="loop"', "/login": b'id="login-form"', "/console": b'id="topnav"', "/flightdeck": b'id="views"'}
        for path, name in PAGES.items():
            code, h, body = get(base, path)
            assert code == 200 and h["Content-Type"].startswith("text/html"), path
            assert marks[path] in body, path
            csp = h["Content-Security-Policy"]
            assert "frame-ancestors 'none'" in csp and "script-src 'self'" in csp and h["Referrer-Policy"] == "no-referrer"
            assert name.endswith(".html")
        # the landing page and the sign-in page never carry the console
        assert b'id="topnav"' not in get(base, "/")[2] and b'id="topnav"' not in get(base, "/login")[2]
        assert b'id="login-form"' not in get(base, "/console")[2]
        # old address of the console
        code, h, _ = get(base, "/index.html")
        assert code == 301 and h["Location"] == "/console"
        # pages only through the table; assets by name; nothing else
        for bad in ("/landing.html", "/console.html", "/../server.py", "/app.css/../x.html", "/x.py"):
            assert get(base, bad)[0] == 404, bad
        assert get(base, "/app.js")[0] == 200 and get(base, "/landing.js")[0] == 200 and get(base, "/login.js")[0] == 200
        # variants of a page or asset name are not pages
        for bad in ("/%2e%2e/server.py", "/Console", "/console/", "/LOGIN", "/app.JS", "/web/app.js", "/.git/config"):
            assert get(base, bad)[0] == 404, bad
        assert get(base, "/login.js?x=1")[0] == 200 and get(base, "/console?x=1")[0] == 200
        # public: health (a count, no device names) and the procedure shapes; everything else needs a token
        assert get(base, "/api/procedures")[0] == 200
        code, _, body = get(base, "/api/health")
        hz = json.loads(body)
        assert code == 200 and hz["targets"] == 1 and "devices" not in hz and b"car-0" not in body
        assert json.loads(get(base, "/api/health", tok)[2])["devices"] == ["car-0"]
        req = urllib.request.Request(base + "/api/procedures", data=b"{}", method="POST")
        try:
            urllib.request.urlopen(req)
            raise AssertionError("POST /api/procedures without a token was accepted")
        except urllib.error.HTTPError as e:
            assert e.code == 401
        assert get(base, "/api/me")[0] == 401 and get(base, "/api/runs")[0] == 401 and get(base, "/api/cast")[0] == 401
        code, _, body = get(base, "/api/me", tok)
        assert code == 200 and json.loads(body)["name"] == "ana"
    finally:
        httpd.shutdown()
        httpd.server_close()
        S.engine.stop()
