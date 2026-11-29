# Kill-switch test procedure (E4-US3, BRD §9)

The BRD requires this test to be **documented and witnessed by at least two team
members** before live trading. Run it in paper mode against live data. Repeat it in
live mode with the capped hot wallet before the first real trade.

An automated version runs in CI on every push:
`tests/test_runner_observability.py::test_kill_switch_halts_running_loop_within_one_second`.
It checks for halt in under 1 second, all open orders cancelled, and a halt event
logged. The manual drill below is the witnessed version.

## Setup

1. `RPC_URL=<Base RPC> python -m engine.main paper`
2. Open the dashboard at http://127.0.0.1:8080. Wait until the range strategy
   shows open orders (staged limit buys).

## Drill

| Step | Action | Expected | Observed (witness fills in) |
|---|---|---|---|
| 1 | Note the time; run `python -m risk.kill_switch on --reason "witnessed drill" --operator <name>` | Command prints `KILL SWITCH ACTIVE` | |
| 2 | Watch the dashboard | Red HALTED banner within ~2s (dashboard refresh). The engine itself halts within 0.25s | |
| 3 | Check open orders | Table shows "none yet" (all cancelled) | |
| 4 | Check logs for `"msg": "halt"` | One halt event with the reason, operator and cancelled order IDs | |
| 5 | Wait one full candle | No new `signal` / `order` events | |
| 6 | Stop the engine and start it again | Refuses to start: "kill switch is active" | |
| 7 | `python -m risk.kill_switch off --operator <name>`, then start | Starts, reconciles, resumes | |
| 8 | Automatic trip: in a scratch config set `risk.max_drawdown_pct = 0.0001` and run until the first fill | Engine halts by itself; halt reason names the drawdown breach; operator `risk-manager` | |

## Sign-off

| Role | Name | Date | Signature |
|---|---|---|---|
| Operator | | | |
| Witness 1 | | | |
| Witness 2 (Affan, per BRD §6.0) | | | |
