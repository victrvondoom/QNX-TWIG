# SIMULATION: demo evidence package (linux-sim)

**This is not QNX evidence.** It is the output of `scripts/evidence.sh` run
with no `TARGET`. The real target code (twigd, libtwig, sensorfuse,
twigbench, twigctl) ran on Linux over `target/sim/`, an emulation of QNX
message passing. It has no priority inheritance, uses the Linux scheduler and
times with `CLOCK_MONOTONIC`. `pidin-info.txt` says pidin was not available.

It is committed as a rehearsal: it shows exactly which files a QNX run
produces and what each one contains. Built from commit `26c133f` with
0 modified files (`provenance.txt`).

The QNX equivalent is produced with:

    source ~/qnx800/qnxsdp-env.sh
    TARGET=root@<qemu-or-board-ip> ARCH=x86_64 scripts/evidence.sh
