# Agent findings: TWIG Exchange mission

## Baseline (before any change)

- Branch `claude/serene-fermat-lbho31` at `4ccee84`, same as `origin/main`. Working tree clean.
- Host tests: **82 passed** (`python3 -m pytest -q host/tests`, about 31 s). The README is current at 82;
  the mission brief's "67" was out of date.
- QNX: no SDP licence and no `qcc`. Nothing has been built or run on QNX. Target C runs only as `linux-sim`.

## Existing architecture reused (not rebuilt)

| Need | Existing piece reused |
|---|---|
| Storage | `store.Store`: SQLite, WAL, numbered additive migrations. Exchange adds migration 4. |
| Audit | `journal.Journal`: hash-chained host journal. Every exchange action is a journal event. |
| Evidence integrity | `ledger.py`: twigd's SHA-256 chain rule (`PREFIX,"h":"..."`). Capsules carry a selectively disclosed slice of the same chain. |
| Statistics | `twig_analyze.summarise`: the recipient recomputes the verdict from the disclosed block events. |
| Knowledge graph | `kg.KG`: bi-temporal edges with source, confidence and scope. Capsule facts are `episodic`, sourced `capsule:<id>`. |
| Authorisation | `security.Gateway` and policy: agents get new read-only skills (`exchange.inspect`, `exchange.plan`, `exchange.attest`); `target.start` still needs human approval. |
| Workflows | `workflow.Engine`: new `reproduce` procedure: plan → (approval) start → watch → acquire → verify → analyze → attest. |
| Redaction | `security.redact` (secrets) plus new path, host, IP, email and user rules. |
| Voice | the existing single browser recogniser and `speak()` in `web/app.js`. Final utterances are routed to the Exchange assistant when its panel is open. No second stack. |
| Languages | the EN/HI/TA keyword lexicon approach from `workflow.LEX`. |
| Simulated target | `sim.SimTwigd`, for end-to-end reproduction tests. |

## Key decisions

1. **Evidence-carrying capsules (selective disclosure of the on-target hash chain).**
   - twigd's ledger is `h_i = SHA256(h_{i-1} || prefix_i)`.
   - A capsule discloses only the lines that matter: the ledger root, `twigd_start` (platform, version,
     guardrail config), the app's `client` registration, and the experiment's `exp_start`, `block*`,
     `exp_end`, `admission`, rollbacks and flag changes.
   - Each run of lines it leaves out is replaced by one `{elided: n, h}` entry, the hash of the last
     line left out.
   - The recipient recomputes the chain and checks it ends at the declared head, with seq continuity.
     Every disclosed event is then bound, in order, to that head. Raw telemetry (window events) is
     not disclosed by default.
2. **Platform comes from the chain, not from the publisher.** The ledger root and `twigd_start` carry
   `platform` (`qnx`, `linux-sim`, or none for the Python test double). If the declared metadata says
   QNX and the chain says linux-sim, the import is refused. A simulation cannot be relabelled as QNX
   evidence.
3. **Re-derivation.** The importer runs the analyser on the disclosed lines. If the publisher's verdict,
   pairs or p-values disagree with the recomputation, the import is refused.
4. **Integrity is not authenticity.**
   - The SHA-256 digest of canonical JSON (the capsule id derives from it) proves the file is unchanged.
   - The chain proves internal consistency up to a head.
   - Neither proves the publisher is honest. The only authenticity signal is the transport's
     attestation: GitHub reports the gist owner's account.
   - With no stdlib Ed25519, there are no signatures. This is stated in the UI and the docs.
5. **Equivocation detection.** Disclosed lines are indexed by `(chain root, seq) → h`. Two capsules from
   the same ledger that disagree at the same seq are flagged as conflicting.
6. **Trust is recipient-local.** Lifecycle: `IMPORTED → INSPECTED → COMPATIBILITY_CHECKED → REPRODUCED →
   LOCALLY_VALIDATED`, or `REPRODUCTION_DISAGREES`. It is stored in the recipient's DB, never in the
   capsule. A capsule that carries trust fields is rejected. Imported verdicts never enter fleet memory
   (`memory.json`), so `rollout` evidence gates cannot be satisfied by someone else's capsule.
7. **Transport.** Local file export and import always work. A GitHub Gist provider (stdlib `urllib`):
   - takes its token from `TWIG_GITHUB_TOKEN` or `GITHUB_TOKEN`;
   - visibility must be chosen explicitly (`unlisted` = secret gist, which is NOT private, or `public`);
   - imports only from `gist.github.com`, `api.github.com` and `gist.githubusercontent.com` over HTTPS;
   - limits size and enforces timeouts.
8. **Assistant.**
   - A deterministic, multilingual dialogue manager on the server, with a preview → confirm → execute
     cycle and server-side pending actions bound to the user, with an expiry.
   - Publishing and reproduction need an explicit confirmation. Reproduction then still needs the
     workflow approval and twigd admission.

## Constraints

- No new dependencies (stdlib only).
- Nothing on the real-time path changes. Exchange is host-only.
- No live GitHub publish is performed by the agent. Publishing to the user's account is the user's
  decision. The provider is tested with a mocked transport.

## Results (end of mission)

- Host tests: **186 passed** (82 before, plus 104 in `test_exchange.py`), under Python 3.13 locally. The
  Exchange and system tests were also run under Python 3.12, the CI version.
- Browser: `scripts/ui-exchange-check.sh` drives the console in headless Chromium and passes. It is also
  the CI job `exchange-ui`. The speech API in that check is a scripted stand-in: it reports a denied
  microphone, then "hears" a Hindi "हाँ". No real audio is used.
- QNX: still nothing built or run on QNX. Every capsule here comes from linux-sim or the Python test double.

## Defects found and fixed during the mission

| Defect | Found by | Fix |
|---|---|---|
| A report-only capsule (`--no-evidence`) kept the ledger's classification, so its own `validate` refused it | reading `validate` while writing tests | `execution_status.source = declared_only` when no evidence is disclosed |
| The attest step crashed when a client had no period (`summary_text` formatted `None`) | the end-to-end reproduce run | guard numeric fields |
| A failed publish crashed in `Journal.append` (`kind` passed twice) | the CLI smoke test | rename to `error_kind` |
| `security.redact` missed GitHub tokens longer than 36 characters, so one could leak into a capsule | privacy test | add GitHub, GitLab, AWS, Slack and private-key patterns to `_SECRET_RE` (stronger for every caller) |
| Assistant lexicon collisions: a gist link read as *publish*; Hindi "करो" ("do") turned "compare" into *confirm* | intent tests | import checked before publish; generic words removed from confirm |
| The assistant reply showed the text "null" | screenshot review | `replaceChildren` stringifies `null`, unlike `h()`; all calls go through a filtering `put()` |

## Incident: one real request to GitHub during development

- **What happened.** While smoke-testing the CLI, `exchange publish ... --yes` was run in this container.
  The container has a `GITHUB_TOKEN` for unrelated purposes, which the provider then accepted as a
  fallback. One POST of the public, simulated demo capsule reached `api.github.com`.
- **Outcome.** GitHub refused it (403). **Nothing was published**, and the journal recorded
  `capsule_publish_failed`.
- **Fix.** The provider now reads only `TWIG_GITHUB_TOKEN`. A generic `GITHUB_TOKEN` is ignored, and a
  test asserts this. Every test uses a mock opener.

## Error sweep (after the mission)

Requested: "fix all errors". CI was green, so the sweep went further: strict warnings, a linter
(ruff: pyflakes, bugbear and pylint error rules), the C build under gcc and clang, the C tests, JS and
shell syntax checks, the agent evals, every `twig exchange` command with good and bad input, and the
browser check.

| Error | Where | Fix |
|---|---|---|
| A missing or unreadable capsule file crashed `exchange verify` and `exchange import` with a traceback | `share.FileProvider.read` | typed `ShareError` (`not_found`, `refused`); the path is not echoed |
| The MCP `twig_verify` tool opened an event log on every call and never closed it | `mcp.py` | read inside `with` |
| Provenance, `uname.txt` and source files were opened without being closed | `capsule.py`, `debt.py` | `with` blocks |
| SQLite connections could not be closed, and `twig serve` did not release its socket, worker or store on Ctrl-C | `store.py`, `__main__.py` | `Store.close()`; `serve` calls `server_close()`, `engine.stop()` and `store.close()` |
| HTTP tests stopped the server loop but left the listening socket open | `test_system.py`, `test_hardening.py` | `server_close()` |
| Tests leaked SQLite connections and files | tests | autouse fixture in `tests/conftest.py` closes every Store a test opens; `with` blocks |
| `security.Call` declared the field `unknown` twice | `security.py` | one declaration |
| "not found" messages showed Python's quoting (`"'tc1-…' matches 0 capsules"`) | CLI, HTTP server, assistant | use the exception's message |
| `/api/exchange/*` relied on the outer handler for a `KeyError` | `server.py` | the route returns 404 itself |
| `assert False` in a test (stripped by `python -O`) | `test_ops.py` | `pytest.raises` |
| An unused variable and unused imports; a closure not bound to its loop variable (latent) | `exchange.py`, `agents.py`, `__main__.py`, `fakes.py`, `debt.py` | removed; bound by default argument |

CI now runs pytest with `-W error::ResourceWarning`, so these leaks cannot come back silently.

Left as they are, on purpose: 5 `zip()` calls in older modules that ruff wants marked `strict=`. Adding
`strict=True` changes behaviour (it raises on unequal lengths) in code paths with no failing case.
Thousands of style-only findings (magic numbers, function length) are not errors.
