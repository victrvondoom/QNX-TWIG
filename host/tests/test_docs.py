"""The documents state the test counts the suite really has.

A judge reads "N tests" in the README and runs pytest: the two must agree. This
test reads every place the documents state a count and compares it with what
this session collected. It runs only when the whole suite is collected (a run
of one file, or with -k/-m, cannot know the total) and skips otherwise.
"""
import os
import re

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def _read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def _all(rel: str, pattern: str) -> list[tuple[str, ...]]:
    found = re.findall(pattern, _read(rel))
    assert found, f"{rel}: no count matching {pattern!r} (if the wording changed, update this test with it)"
    return [f if isinstance(f, tuple) else (f,) for f in found]


def test_documented_test_counts_match_the_suite(request):
    items = request.session.items
    collected = {os.path.basename(str(i.fspath)) for i in items}
    every = {f for f in os.listdir(HERE) if f.startswith("test_") and f.endswith(".py")}
    # testscollected counts before -k, -m, --deselect or --lf drop anything; items is what runs
    if collected != every or request.session.testscollected != len(items):
        pytest.skip("checks the documented totals only when the whole suite is collected")
    total = len(items)
    exchange = sum(os.path.basename(str(i.fspath)) == "test_exchange.py" for i in items)

    wrong = []

    def expect(rel, pattern, want, label):
        for got in _all(rel, pattern):
            if [int(g) for g in got] != want:
                wrong.append(f"{rel}: {label} says {'/'.join(got)}, the suite has {'/'.join(map(str, want))}")

    expect("README.md", r"the host has (\d+) tests", [total], "the 60-second table")
    expect("README.md", r"runs the (\d+) host tests", [total], "Try it without QNX")
    expect("README.md", r"\| Host tests \| (\d+)/(\d+) pass", [total, total], "the status table")
    expect("README.md", r"\| Host tests \| \d+/\d+ pass \((\d+) core tests.*?plus (\d+) Exchange tests\)",
           [total - exchange, exchange], "the core/Exchange split")
    expect("README.md", r"\*\*verified on host\*\*: (\d+) tests", [exchange], "the Exchange status row")
    expect("docs/TEST_MATRIX.md", r"Totals: (\d+) pytest tests", [total], "the totals")
    expect("docs/ARCHITECTURE.md", r"\((\d+) tests in total", [total], "the test list")
    expect("docs/HACKATHON_EVIDENCE.md", r"\| Host tests \| (\d+)/(\d+) pass", [total, total], "the status table")
    expect("docs/EXCHANGE.md", r"test_exchange\.py` has (\d+) tests", [exchange], "the Exchange tests")
    assert not wrong, "documented test counts are stale:\n  " + "\n  ".join(wrong)
