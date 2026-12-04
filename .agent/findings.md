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
