# QNX evidence: scenario K re-run on QNX 8.0 (QEMU/KVM virtual machine)

Scenario K was INCONCLUSIVE in the full run (`../twigbench-qnx-x86_64-qemu/`)
because it could only switch to another uid with Linux's `setpriv`. After the
fix (commit `d03a994`: on QNX it uses `on -u 65534:65534`), the author re-ran
it alone on the same VM:

    cd host && python3 -m twig bench run K --target root@<vm-ip> --arch x86_64

**K: PASS on QNX.** As uid 65534, `twigctl set` and `twigctl clear` were
refused ("not permitted: state-changing commands need root, twigd's uid or the
-G group"), `twigctl status` was allowed, and twigd logged `command_denied`
with `last_uid: 65534`, the uid QNX's `ConnectClientInfo()` reported for the
sender. The owner's (root's) set was accepted. The ledger verifies (36
events, anchored).

`summary.md` records the compiler as `qcc 12.2.0,gcc_ntox86_64 (default)`,
the fixed provenance line (finding Q4). The author's home directory is
replaced by `$HOME` in the text logs; `K/events.jsonl` is byte-for-byte as
fetched. Virtual machine, not a board.
