# TwigBench results — platform `qnx`

git `d03a994aef96cc74ba0799fd4a6984064955f149` (dirty files: 0), compiler `qcc 12.2.0,gcc_ntox86_64 (default)`, started 20261206-130528

| Scenario | Verdict | Windows | Misses | Max cycle (µs) | Rollbacks |
|---|---|---|---|---|---|
| K Command authorisation by sender credentials | **PASS** | 26 | 0 | 50 | – |

## K. Command authorisation by sender credentials — PASS
- ✅ other user's set refused: ["not permitted: state-changing commands need root, twigd's uid or the -G group"]
- ✅ other user's clear refused: ["not permitted: state-changing commands need root, twigd's uid or the -G group"]
- ✅ other user's status allowed: {"ok": true}
- ✅ refusal logged with the sender's uid: [{"t": 6312039243425, "seq": 6, "ev": "command_denied", "count": 1, "last_pid": 7708696, "last_uid": 65534, "h": "26cc61720504e2777a7d227ccf6f71e47c3953c90a1a8821d83fa889274873c8"}]
- ✅ owner's set accepted: {"ok": true, "gen": 1, "exp": {"id": "", "state": "idle", "block": 0, "blocks": 0, "trips": 0}, "ledger": {"seq": 8, "head": "358fad123b35de4779e289126dccce2907745416b3e711abc97a4d208050c070"}}
- ✅ ledger verifies: {"ok": true, "events": 36, "chains": 1, "head": "abaa528740b5503a607c9ac94a08cd9937896def696ecd8ae0b3911fe882e655", "seq": 35, "anchor": {"seq": 34, "head": "2d868793cc9661d8ebb635ccaac6c56add48d90c95425aad906e72c9faf9502e"}, "anchored": true}
