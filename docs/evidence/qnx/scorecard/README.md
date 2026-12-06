# Read this first: parts of SCORECARD.md's fixed text are wrong for this run

`SCORECARD.md` is kept exactly as `scripts/judge.sh` printed it on a QNX 8.0
x86_64 (QEMU/KVM) virtual machine. At that time the scorecard's fixed text did not yet
depend on where the evidence came from, so it contradicts its own QNX row:

- The paragraph under the counts says the target runs on `target/sim` and that
  "the QNX row stays BLOCKED". **Wrong for this run**: the evidence package came
  from the QNX target (`platform=qnx`, built with `qcc`), and the QNX row is
  **PASS**.
- The footer says BLOCKED "needs real QNX hardware". It needs a QNX target, board
  or VM; this run used a VM, which is not hardware.
- The `ab-kalman` row says "not proven on a simulation". The package is from
  QNX; that row wording was also a scorecard bug, fixed in commit `af940a8`.

The rows themselves are correct. `scripts/judge.py` now writes the paragraph
from the run's own result and prints the target's `uname` in the QNX row.
