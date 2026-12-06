# TWIG Flight Deck

Open `/flightdeck` in the console (`twig serve`, sign in with a `twig user add` token). Three.js 0.160.0 (MIT) is
bundled in `host/twig/web/three.module.min.js`; no CDN, no paid service. WebGL missing → the 2D topology is used.

## One interface
The Flight Deck uses the console's stylesheet (`app.css`), header, navigation and contrast toggle. The navigation, the
landing page's "Inside" list and the health pill are built from the server (`/api/modules`, `/api/health`), the view
tabs and speed options from code, and the scene colours are read from the stylesheet's tokens. No module list is typed
into a page.

## Sources (server-built list, chosen by id, never by path)
| Source | Provenance badge | Contents |
|---|---|---|
| `ev:docs/evidence/qnx/...` | **QNX TARGET DATA** | ledger windows, `set`/`rollback` events, kernel trace IPC edges, `why.json` miss explanation |
| `ev:docs/evidence/sim/...` | LINUX-SIM (not QNX) | same, from the Linux emulation |
| `model:*` | MODEL (simulation, not target) | deterministic scheduling model of the virtual **INDUSTRIAL VEHICLE CONTROL TWIN** (10 processes, arbiter vs untrusted advisory AI) |

The badge comes from the data (`platform` in the ledger), not from the UI. The ledger hash chain is re-verified when
the replay is built; a tampered ledger shows `CHAIN BROKEN`.

## Views
A physical (illustrative truck; colour = guardrail state) · B process topology (trust boundary, edges from real
MsgSend/Reply pairs) · C CPU/scheduling (MODEL thread states on CPU slabs; for target data, window max ÷ budget per app) ·
D IPC (particle rate ∝ log transaction count — decoration, not data; purple = over budget) · E safety/rollback gauges.
Playback: play/pause, step, scrub, speed, jump to miss/rollback, before/after comparison, filter, keys `Space J ← →`.
Click a miss: the causal chain lists the ledger line, the kernel-trace cause (`why.json`), slowest IPC path, rollback
and applied events, ledger status — each with its source reference. A miss with no kernel-trace explanation says
INCONCLUSIVE.

## Honesty limits
- Truck wheels/road motion and IPC particles are illustrative. In MODEL replays the rollback is a modelled rule.
- Thread/CPU lanes exist only for MODEL replays; target replays have no per-thread lane yet (kev segments are not exported to the deck).
- Live observation of a connected target is **not implemented**; replays only.
- Check: `scripts/flightdeck-check.sh` (Playwright). It ran with SwiftShader software GL.
