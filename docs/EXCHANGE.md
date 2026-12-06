# TWIG Exchange

**Share a real-time experiment with another engineer as a file that carries
its own on-target evidence. They can check it, compare it, and reproduce it
under their own approvals and guardrail. Knowledge travels; safety authority
stays local.**

> **Evidence status.** Every capsule in this repository and in its tests comes
> from the **linux-sim** build or from the Python test double, and is labelled
> SIMULATION. Nothing has been measured on QNX. The GitHub Gist transport is
> tested against a **mock** of GitHub's API only; no capsule has been published
> to GitHub by this project.

## Why this exists

The usual way to share a measurement is a screenshot, a spreadsheet row, or
"Kalman was 50 % better on my rig". The recipient cannot tell:

- whether the numbers were edited;
- whether it ran on QNX or in a simulation;
- whether the verdict follows from the data;
- whether it would hold on their own system.

TWIG Exchange answers the first three from the file itself. For the fourth it
gives a guarded way to find out.

## What is different about a TWIG capsule

| Property | How | What it does **not** prove |
|---|---|---|
| **Integrity** | SHA-256 over canonical JSON; the id is `tc1-` plus the first 24 hex digits of the digest | who made it |
| **Evidence-carrying** | It carries a *selectively disclosed slice* of twigd's on-target hash chain, `h_i = SHA-256(h_{i-1} ‖ prefix_i)`. Each run of lines left out is replaced by `{elided: n, h}`. The recipient recomputes the chain from its root to the declared head, and checks that every `seq` matches its position, so elided counts cannot be faked. | that the head came from a real target (see the threat model) |
| **Re-derived verdict** | The recipient runs the same analyser (`twig_analyze.summarise`) on the disclosed lines. If the verdict, pairs, p-values, measurements or guardrail settings disagree, the import is refused. | that the target measured honestly |
| **Platform from the chain** | `qnx`, `linux-sim` or the test double is read from the ledger's root and `twigd_start` lines. It is never taken from the publisher's metadata. A capsule that declares QNX over a linux-sim chain is refused, and so is a `provenance.txt` that contradicts the ledger. | that a determined forger did not build a fake "qnx" chain |
| **Equivocation detection** | Disclosed lines are indexed by `(chain root, seq) → h`. Two capsules cut from one ledger that disagree at the same position are flagged and the second is refused. | anything about ledgers never seen before |
| **Recipient-local trust** | Trust state lives in the recipient's store. A capsule carrying `trust`, `verified`, `permissions`, `policy` and similar fields is refused. | n/a |
| **Privacy by construction** | Only allowlisted fields are read from an evidence package. Free text is scrubbed of paths, IPs, `user@host`, hostnames, local user and host names, and tokens (GitHub, GitLab, AWS, Slack, bearer, private keys, environment secrets). A ledger line with sensitive content is withheld, never edited, and the chain still verifies. Raw per-window telemetry is off by default. | anything you type that does not look like a secret |

**Integrity, authenticity, reproducibility and validity are four different
questions,** and the UI and CLI answer each one separately:

| Question | Answered by |
|---|---|
| Is the file unchanged? | the digest |
| Are the disclosed events consistent, in order, up to a head? | the chain slice |
| Do the numbers follow from those events? | re-derivation |
| Where did it run? | the ledger (QNX, linux-sim or test double) |
| Who published it? | only the transport's attestation (GitHub reports the gist owner's *account*). The pseudonym is self-chosen. |
| Is the measurement authentic? | **not provable from a capsule**. There are no signatures: the Python standard library has no Ed25519, and the project adds no dependencies. |
| Does it hold here? | only a local reproduction |

## Trust lifecycle (on the recipient's installation)

```
IMPORTED → INSPECTED → COMPATIBILITY_CHECKED → REPRODUCED → LOCALLY_VALIDATED
                                                         ↘ REPRODUCTION_DISAGREES
```

- **Forward only.** Every transition is a hash-chained journal event and a
  knowledge-graph fact.
- **LOCALLY_VALIDATED** needs a local run whose own ledger says `qnx` or
  `linux-sim`. A run against the Python test double stops at REPRODUCED.
- **An imported verdict never becomes local evidence:**
  - it is never written to fleet memory (`memory.json`), so it cannot satisfy
    a rollout's evidence gate;
  - its knowledge-graph facts are `episodic`, sourced `capsule:<id>`, with
    confidence 0.5 (re-derived) or 0.2 (report only);
  - its variants are stored as `capsule_variant`, so they never enter the
    variant catalogue.
- **Reproducing** creates a `reproduce` workflow run:
  capsule → catalog → plan → **start (needs an approver)** → watch → acquire →
  quality → analyze → attest. twigd's admission control and guardrail still
  decide on the target. The spec is rebuilt from validated fields, never
  copied as text. The local result becomes a new local capsule that cites the
  original (`declared.reproduction_of`).
- **Nothing happens on its own.** No experiment starts, no flag is set, no
  latch is cleared and nothing is deployed. Imported text never reaches an
  agent as instructions: instruction-like phrases are flagged and shown as
  data.

## Comparison

`compare A B` checks every dimension that changes what a number means:
- where it ran;
- twigd version and clock;
- declared architecture, QNX release and environment;
- application, flag, control → treatment;
- priority, period and budget;
- guardrail settings.

It returns one of:

| Result | When |
|---|---|
| `COMPARABLE` | every dimension matches |
| `COMPARABLE_WITH_CAUTION` | some dimensions differ in ways a person should judge |
| `TIMING_NOT_COMPARABLE` | different platforms: the timing does not transfer |
| `NOT_COMPARABLE` | different experiments |

A sentence explaining the result comes with it. A Kalman-vs-EMA result from a
simulation and one from a QNX ledger are `TIMING_NOT_COMPARABLE`, and the UI
says so.

## Sharing

| Transport | Status |
|---|---|
| **File** (`<id>.twig-capsule.json`) | Always available. Send it by email, chat, a repository or a USB stick. Import accepts `.json` only, at most 2 MiB, UTF-8, depth-limited, with binary content sniffed. |
| **GitHub Gist** | Needs `TWIG_GITHUB_TOKEN` (gist scope). A generic `GITHUB_TOKEN` is ignored on purpose: it is often set for something else. **Visibility must be chosen every time:** `unlisted` is a GitHub *secret* gist, which is **not private** (anyone with the link can read it); `public` is listed and searchable. A publish is recorded only after GitHub returns the gist **and** a read-back of the stored file has the same digest. Import contacts only `gist.github.com`, `api.github.com` and `gist.githubusercontent.com`, over HTTPS. Redirects elsewhere are refused, and localhost, IP addresses, internal names, credentials in URLs and non-443 ports are refused before any request. **Tested with a mock transport only.** |

## The assistant (voice or typed; English, Hindi, Tamil)

The assistant is a deterministic dialogue manager on the server. It is not a
chatbot and not an agent. It recognises these intents:
- share, publish, import;
- search, explain, compare, compatibility;
- reproduce;
- confirm, cancel, help.

It uses a small keyword lexicon per language, in the same style as the
workflow router.

- **Read-only intents answer at once.**
- **Consequential intents only create a pending action with a preview.** These
  are share, publish, import and reproduce. A pending action is stored on the
  server, bound to the person, single-use, and expires after 180 s. It runs
  only when the same signed-in person confirms it: with a button, or by saying
  "yes", "हाँ" or "ஆம்".
- **Confirming a reproduction only creates the run.** Its start step still
  waits in the approvals queue. The assistant cannot approve.
- **Voice uses the console's single recogniser** in `web/app.js` (browser
  speech, `en-IN`, `hi-IN` or `ta-IN`):
  - it listens only between clicks on the microphone button;
  - only the final text reaches the server, never audio;
  - a denied microphone permission produces a clear message, and typing works
    the same;
  - replies are spoken with the browser's speech synthesis.
- **Language.** Replies are localised. The `explain` text itself is generated
  in English, and the reply says so.

## Use it

CLI (`cd host`):

```bash
python3 -m twig exchange preview ../docs/evidence/sim/demo-linux-sim/events.jsonl --exp ab-kalman
```

```bash
python3 -m twig exchange create ../docs/evidence/sim/demo-linux-sim/events.jsonl --exp ab-kalman --publisher chennai-dev
```

```bash
python3 -m twig exchange verify tc1-XXXX.twig-capsule.json
```

```bash
python3 -m twig exchange import tc1-XXXX.twig-capsule.json
```

```bash
python3 -m twig exchange list
```

```bash
python3 -m twig exchange explain latest
```

```bash
python3 -m twig exchange compare tc1-AAAA tc1-BBBB
```

```bash
python3 -m twig exchange compat latest --device default
```

```bash
python3 -m twig exchange reproduce latest --as ana
```

```bash
TWIG_GITHUB_TOKEN=... python3 -m twig exchange publish tc1-XXXX --visibility unlisted --yes
```

Without `--yes`, `publish` shows what would be published and exits 1.
`verify` checks a file without importing it.

Web console: `python3 -m twig serve --sim 1`, open `/login`, sign in, then choose
**Exchange**. HTTP API: `/api/exchange/*`, covering summary, experiments,
preview, capsules, the capsule actions (inspect, export, compat, publish,
reproduce), import, compare, providers, and the assistant with its confirm
and cancel endpoints. Reads need the `read` permission; create, import,
publish and reproduce need `intent`.

## Capsule format v1

`schema: "twig-experiment-capsule"`, `schema_version: 1`. A newer version is
refused with "capsule format vN is newer than this TWIG supports".

| Section | Content | Provenance |
|---|---|---|
| `title`, `summary`, `publisher.pseudonym` | scrubbed free text | publisher |
| `publisher.location` (optional, v2) | `{label, lat, lon}`: a city the publisher chose to declare, rounded to 0.1° (about 11 km) | publisher, **declared, never verified** |
| `source` | platform, classification, twigd version, proto, clock rate | **ledger**; `declared` holds allowlisted publisher declarations (commit, architecture, compiler, OS release, QNX version, environment) |
| `workload` | application, priority, period, budget, window size | ledger |
| `guardrail` | the guard and tail-risk settings twigd ran with | ledger |
| `experiment` | flag, arms, blocks, washout, seed, schedule, end reason | ledger |
| `measurements` | per-arm block aggregates, deadline misses, worst p99/budget, rollbacks, rollback latency | ledger, recomputed |
| `statistical_result` | verdict, pairs, metric Δ, paired-t and always-valid p, latency non-inferiority | recomputed by the recipient |
| `execution_status` | source, `is_simulated`, `evidence_included`, plain-language meaning | from the chain |
| `evidence` | chain slice (`entries`, `head`, `length`), the events file's SHA-256, binary SHA-256s | ledger |
| `redaction` | what was removed (kind and field only), excluded, withheld; raw telemetry flag; line counts | builder |
| `capsule_id`, `integrity` | digest over everything else | builder |

The demo capsule for `ab-kalman` discloses 51 of 5220 ledger events (25 KB).

**Format versions.** A capsule without a location is written as v1, exactly
as before, so older TWIG installations still read it. A capsule that declares
a location is written as v2. An older installation refuses it with "capsule
format v2 is newer than this TWIG supports: upgrade TWIG to read it". A v1
capsule that carries a location, or a location finer than 0.1°, is refused.

## Threat model

| Threat | Mitigation | Residual |
|---|---|---|
| Edit a number after sharing | digest; re-derivation | none for disclosed data |
| Rewrite a verdict and reseal | re-derivation refuses it | — |
| Edit, reorder or drop a disclosed ledger line | chain recomputation; `seq` continuity; `head`/`length` | — |
| Relabel a simulation as QNX | platform from the chain; declared-vs-ledger check; `provenance.txt` check at build | a forger who fabricates a whole chain with `platform: qnx` from scratch. The chain proves consistency, not origin. Host-side ledger anchors (recorded when the host reads a target) and a recipient’s own reproduction are the defences. |
| Two different histories from one ledger | equivocation index | only across capsules this installation has seen |
| Capsule tries to grant trust or permissions | recipient-only fields refused; trust is local; agents get read-only exchange skills | — |
| Prompt injection in capsule text | flagged; shown as data; never passed to an agent as instructions | — |
| Code execution from a capsule | JSON only, no hooks; no pickle, eval, exec or dynamic import in the import path (asserted by a test) | — |
| SSRF through an import link | gist hosts only; HTTPS; port 443; no credentials in URLs; foreign redirects refused; size limits; timeouts | — |
| Token leak | token only from `TWIG_GITHUB_TOKEN`; never logged, returned, stored or exported; error text redacted (tested) | — |
| Leaking private data when sharing | allowlisted fields; free-text scrub; sensitive ledger lines withheld; raw telemetry off; preview before create | free text that does not look like a secret |
| Voice acting on its own | consequential intents need a confirmation from the same person; reproduction also needs an approver | — |

## Tests

`host/tests/test_exchange.py` has 115 tests. They cover:
- **creation:** sim and synthetic QNX-labelled ledgers, raw telemetry opt-in,
  report-only capsules;
- **integrity:** 13 tampering cases and 8 unsafe-input cases;
- **privacy:** paths, IPs, user@host, hostnames, local names, tokens, withheld
  ledger lines, allowlisted provenance;
- **import and journey:** duplicates, equivocation, refused imports store
  nothing, injection-like text;
- **lifecycle and reproduction:** approval gating, rejection, validation
  requires a real target source, imports never reach memory;
- **search and comparison;**
- **geography:** every QNX site sourced and on land (coastal cities within one
  0.5° cell), coordinates rounded to city precision, the installation site
  approver-only and journaled, opt-in capsule locations sealed and declared,
  finer, NaN or invisible-character locations refused, v1 compatibility,
  malformed site files and wrong-shaped request bodies refused;
- **the Gist transport, MOCK PROVIDER:** read-back, typed failures, no request
  without a token, the generic token ignored, 11 refused URLs, redirects,
  truncated raw links;
- **the assistant in three languages:** person-bound, single-use, expiring
  pending actions; viewer refusals; honest publish without a token;
- **the HTTP API and the CLI.**

`scripts/ui-exchange-check.sh` drives the console in headless Chromium. It
also runs in CI as the `exchange-ui` job.

**What the map draws, and what it does not claim.** The Exchange page opens
on a world map. It can be shown as a globe or flat; the two views morph.
Every point on it comes from stored data, and there are only three kinds:

| Point | Where it comes from | What it means |
|---|---|---|
| **QNX sites** | `host/twig/geo/qnx_sites.json`: 13 QNX / BlackBerry QNX offices, labs and engineering centres in 11 cities, each with the public page that states it (mostly qnx.software/en/contact), checked 2026-12-04 | Reference only. TWIG has no connection to these sites. Two entries come from press material and are marked as possibly outdated. |
| **This installation** | Set by an approver in the console (`POST /api/geo/here`) or with `twig geo set SITE_ID\|"CITY@LAT,LON" --as NAME`; stored in the store and journaled | Where the people running this installation say it is. Nothing is drawn until someone sets it; it is never guessed. |
| **Capsule origins** | `publisher.location` inside a received capsule | Where the publisher *declared* they were, at city precision. It is sealed, so it cannot change in transit, but TWIG cannot verify it. The capsule's trust panel says so. |

- **Arcs.** An arc runs only from a declared origin to this installation.
  Colour shows trust here: sand for received, coral for validated here, purple
  for "reproduction disagrees". A dashed arc means simulation or unverifiable.
- **No invented positions.** A received capsule without a declared location
  is listed beside the map, under "Received without a location". It is not
  drawn. Before an approver places this installation, no arcs are drawn and
  the map says so.
- **Land.** The coastlines are Natural Earth 1:50m land (public domain),
  rasterised once by `scripts/gen-land-mask.js` into a 0.5° bitmask
  (`host/twig/geo/land.json`, 43 KB). At that resolution a coastal city can
  fall in a sea cell (Shanghai does); its pin is still drawn at its real
  coordinates.
- **Live.** While the map is on screen it re-reads `/api/geo` every 15 s. A new
  capsule, a reproduction result or a moved installation appears without a
  reload. Hovering a point shows its details; the site list gives each source.
- **Sharing a location is opt-in.** The share form and `twig exchange create
  --location` offer "not shared" (the default), "this installation", or a
  typed city. The preview shows the location before anything is created.
- **Live values only.** The ticker and the readouts show values from the
  API. On the home page, the dot-matrix field behind them is decoration and is
  labelled as such.
- **Everything moves, nothing is invented.** `web/motion.js` animates the
  console without touching what it says: headings and prose rise in word by
  word (the text in the DOM is unchanged), cards and rows reveal as they
  scroll into view, numbers count to their value and always end on the exact
  figure the API returned, cards and doors follow the pointer, and the nav
  indicator slides to the current view. The home figures (every 10 s), the
  Exchange tiles and ticker (every 15 s) and the metrics view (every 15 s) are
  re-read from the API while on screen and change in place; a figure that
  changed counts from its old value to the new one. A view that re-renders in
  place (a run refresh, a metrics refresh) does not replay its entrance.

The assistant's tactile button is the console's one microphone switch. Its
screen shows the real state: idle, listening, thinking, waiting for your yes,
done or refused. The stepper under it is the real safety flow: ask, preview,
confirm (by the same person), approve (by an approver), then the target
decides. Under `prefers-reduced-motion` nothing animates: no word or panel
entrances, no counting, no pointer effects; values still refresh.

`scripts/exchange-demo.sh` is the one-minute walkthrough from the README. Two
installations share a capsule, and three forgeries are tried. The script fails
if any forgery is accepted. CI runs it on every push.

## What is not done

- No signatures. Authenticity rests on the transport's account attestation
  and on local reproduction.
- The Gist path has not been exercised against the real GitHub API.
- No capsule from a QNX target exists yet. A QNX evidence package does
  (`docs/evidence/qnx/`, QNX 8.0 in a virtual machine), but no capsule has
  been made from it.
- The `explain` text is English-only.
- The QNX site list is a snapshot of public pages, refreshed by hand. TWIG
  does not fetch it at run time.
- Equivocation detection only sees capsules this installation has imported.
