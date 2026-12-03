"""Cross-check: the C EVT module (target/twigd/evt.c, built for Linux by
`make -C target PLATFORM=linux-sim`) and its Python twin must agree on every
case of target/tests/evt_test.c. Skipped when the C build is absent."""
import json
import math
import pathlib
import subprocess

import pytest

from twig import evt

ROOT = pathlib.Path(__file__).resolve().parents[2]
BIN = ROOT / "target/build/linux-sim/evt_test"


def _lcg(seed):
    s = seed
    while True:
        s = (s * 6364136223846793005 + 1442695040888963407) % 2**64
        yield ((s >> 11) + 0.5) / 9007199254740992.0


def _cases():
    src = (ROOT / "target/tests/evt_vectors.inc").read_text()
    gumbel = [float(v) for v in src.replace("\n", "").split(",") if v.strip()]
    u = _lcg(7)
    par = [100000.0 * next(u) ** (-1 / 2) for _ in range(64)]
    u, a, ar = _lcg(99), 0.0, []
    for _ in range(64):
        a = 0.8 * a + (next(u) - 0.5) * 20000.0
        ar.append(200000.0 + a)
    return {"gumbel": (gumbel, 140000.0), "ramp": ([50000 + 1000.0 * i for i in range(40)], 140000.0),
            "pareto2": (par, 1e7), "ar1": (ar, 1e7), "flat": ([7.0] * 8, 6.0)}


@pytest.mark.skipif(not BIN.exists(), reason="build target with PLATFORM=linux-sim first")
def test_c_and_python_evt_agree():
    out = subprocess.run([str(BIN)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stdout
    lines = [json.loads(l) for l in out.stdout.splitlines()]
    cases = _cases()
    for c in lines:
        if "case" not in c:
            continue
        x, budget = cases[c["case"]]
        f = evt.fit(x, budget, 1.0)
        assert f.status_name == c["status"], c["case"]
        assert f.independent == bool(c["independent"]), c["case"]
        for k in ("mu", "beta", "runs_z", "r1", "xi", "pwcet_1e9"):
            assert math.isclose(getattr(f, k), c[k], rel_tol=1e-6, abs_tol=1e-6), (c["case"], k)
        for k in ("p_exceed", "p_exceed_lo"):
            assert math.isclose(getattr(f, k), c[k], rel_tol=1e-6), (c["case"], k)
            assert getattr(f, k) > 0, "probabilities are never reported as exactly zero"
