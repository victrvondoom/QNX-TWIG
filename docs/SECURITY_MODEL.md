# Security model

Status labels are as in ENGINEERING_FINDINGS.md. Target-side controls are
verified only in the Linux simulation build unless stated otherwise.

## Assets

1. **Real-time behaviour of the target application.** The application must
   keep meeting its deadlines whatever the host, an agent or an operator does.
2. **Integrity of the flag state** on the target: which variant runs.
3. **Integrity of the evidence**: twigd's ledger and the host journal.
4. **Host credentials**: user tokens, the grant-signing key, and API keys
   (Sarvam, Flagsmith).

## Trust boundaries

```
 browser / CLI / MCP client ──(token in Authorization header)──► host console (twig serve)
                                                                     │  gateway: grants, approvals,
                                                                     │  schemas, budgets, rate limit
                                                                     ▼
                                                          ssh (operator's keys) ──► QNX target
                                                                                       │
                     other local processes ──(QNX message passing)──► twigd ◄── registered RT apps
```

**Before sign-in** a browser can reach only the landing and sign-in pages,
their assets, `/api/health` (whether the server is up, the kill switch, a
count of targets; device names need a token) and `/api/procedures` (step
ids, agents, skills and gates of each procedure; never arguments, device
names or request text). Pages carry `frame-ancestors 'none'`, `base-uri
'none'`, `form-action 'self'` and `Referrer-Policy: no-referrer`. The
console page itself is static: hiding it from someone without a token is a
convenience, the API's token check is the boundary.

**The target is the final authority.** Every request, whoever sends it
(a person, a script or an AI planner), passes twigd's admission control:
- declared schema;
- the guardrail cannot be disabled;
- latched values cannot be re-applied until cleared;
- whole-spec accept or reject.

Nothing on the host can bypass this.

## Controls on the target (twigd)

| Control | Mechanism | Status |
|---|---|---|
| Who may change state | SET, START, ABORT, CLEAR and CONFIG need root, twigd's effective uid, or the effective gid given with `-G`. Credentials come from `ConnectClientInfo()` on the sender's `scoid` (kernel-reported, not from the message). STATUS and VALIDATE are read-only and open. Refusals return `EPERM` and are logged as `command_denied` with the uid. | **FIXED BUT NOT TARGET-VERIFIED** (scenario K in linux-sim) |
| Schema enforcement | Values outside the application's declaration are refused, including on registration (duplicate or invalid declarations) | **FIXED BUT NOT TARGET-VERIFIED** |
| Guardrail cannot be turned off | `guard ≥ 1`, `warmup_guard ≥ 1`, `miss_budget ≥ 1`. Only the *predictive* layer can be disabled (`tail_risk_ppm 0`). | **FIXED BUT NOT TARGET-VERIFIED** |
| Latch | A rolled-back value is refused until an operator runs `clear`. Agents can never call `target.clear` (`never_agents`). | **FIXED BUT NOT TARGET-VERIFIED** (scenario H) |
| Forged telemetry pulses | Accepted only from the registered client's `scoid` for its slot. Others are counted and logged once per tick. | **FIXED BUT NOT TARGET-VERIFIED** (scenario G) |
| Log injection | Client-supplied strings are escaped before they enter the ledger | **FIXED BUT NOT TARGET-VERIFIED** |
| Evidence integrity | SHA-256 hash chain with per-line `seq`; heads anchored by the host (see below) | **FIXED BUT NOT TARGET-VERIFIED** |
| Supervisor loss | A client falls back to its declared defaults when twigd dies or hangs | **FIXED BUT NOT TARGET-VERIFIED** (scenarios F, F2) |
| Shared memory | `/twig` is created 0644 (read-only to clients); per-client rings 0660 | written; not audited against QNX shm permission semantics |
| Name squatting | A process that registers `twig` before twigd receives clients' messages. Not prevented: start twigd early from the system startup script and/or use a non-default `-n` name. | **NOT IMPLEMENTED** |
| Abilities (`procmgr_ability`) | twigd does not drop abilities after startup | **NOT IMPLEMENTED** |

## Controls on the host (`host/twig/`)

| Control | Mechanism | Status |
|---|---|---|
| Users | Tokens from `twig user add`, stored as SHA-256 hashes; roles map to permissions (`security.load_policy`) | **FIXED AND VERIFIED ON HOST** |
| Tokens never in URLs | Only `Authorization: Bearer`. The live stream uses a single-use, 60 s, hashed ticket from `POST /api/stream-ticket`. | **FIXED AND VERIFIED ON HOST** (H5) |
| Agent grants | HMAC-SHA256-signed, run-scoped, expiring, with call budgets; revoked when the run ends or is cancelled | **FIXED AND VERIFIED ON HOST** |
| Signing key | A file (`$TWIG_KEY_FILE` or `grant.key` beside the DB), 0600, never in the database. Group- or world-readable files are refused. | **FIXED AND VERIFIED ON HOST** (H4) |
| Approvals | `target.start`, `target.set`, `target.abort` and `rollout.stage` need a human approval, optionally four-eyes | **FIXED AND VERIFIED ON HOST** |
| Never-agent tools | `target.clear`, `policy.edit`, `capability.set`. A policy override can only narrow agent permissions. | **FIXED AND VERIFIED ON HOST** |
| Rate limiting | Per principal per minute, in the store, shared by all processes | **FIXED AND VERIFIED ON HOST** (H6) |
| Timeouts | A cancel event is checked before side effects; unknown outcomes are reconciled or dead-lettered, never blindly retried; late completions are journaled | **FIXED AND VERIFIED ON HOST** (H3) |
| Untrusted target output | Marked untrusted and scanned for injection text; it cannot trigger actions | **FIXED AND VERIFIED ON HOST** |
| Redaction | Secrets redacted from tool outputs; PII scrubbed from human comments | **FIXED AND VERIFIED ON HOST** |
| Kill switch | `twig kill on` denies every tool call | **FIXED AND VERIFIED ON HOST** |
| Journal | Hash-chained; also records every target ledger anchor | **FIXED AND VERIFIED ON HOST** |
| Web headers | CSP `default-src 'self'`, `nosniff`, `no-store`, 64 KiB body limit, static path allow-list | **FIXED AND VERIFIED ON HOST** |
| TLS | None. The server binds `127.0.0.1` by default. For remote access, put it behind a TLS-terminating reverse proxy (or an SSH tunnel), and do not bind it to a public interface. | **NOT IMPLEMENTED** |
| Standalone `twig mcp --allow-writes` | Calls twigctl directly. twigd admission applies, but there is no host approval step. Prefer system mode (`TWIG_TARGET` set, through the gateway). | **NOT IMPLEMENTED** (documented duplication, H8) |

## Independent anchoring of the target ledger

A hash chain alone cannot stop someone who can rewrite the whole file. Every
twigctl reply therefore includes `ledger: {seq, head}`. The host records each
new head as a `ledger_anchor` event in its own journal (a separate machine
and a separate chain) and in the `anchors` table. To check a log later:

```bash
cd host && python3 -m twig verify events.jsonl --device car-17
```

The check fails if any head the host saw is missing from the file. This
detects truncation and rewriting after the fact. It cannot detect tampering
that happened *before* the host first looked; only frequent status polling
narrows that window.

## Secrets

- No secret is committed. `.gitignore` covers `*.db` and `grant.key`.
- API keys are read from the environment only: `SARVAM_API_KEY`,
  `TWIG_LLM_KEY` and `FLAGSMITH_ENVIRONMENT_KEY`.
- The browser never sees an API key. Voice uses the browser's own speech
  engine; no microphone audio is sent to the twig server or to third parties
  by twig itself. The browser vendor's speech service may process audio
  according to its own policy, and the UI should say so before first use.
