"""MA200 paper bot: one daily check.

Dry-run by default; --submit places a PAPER order after confirmation.

    python -m engine.paper_bot                # show what it would do, submit nothing
    python -m engine.paper_bot --submit       # confirm, then submit to paper account
    python -m engine.paper_bot --submit --yes # unattended paper submission (scheduler)
"""

import argparse
import sys
from datetime import datetime, timedelta, timezone

from engine.config import Config, load_credentials
from observability.journal import Journal
from risk.pre_trade import buy_notional, pre_trade_blocks
from strategies.ma200_trend import evaluate


def run_once(
    cfg: Config,
    broker,
    journal: Journal,
    now: datetime,
    submit: bool = False,
    confirm=lambda prompt: input(prompt).strip() == "YES",
) -> str:
    """Returns the outcome recorded in the journal."""
    mode = "SUBMIT" if submit else "DRY_RUN"
    base = dict(mode=mode, strategy_version=cfg.strategy_version, symbol=cfg.symbol)

    def done(outcome, detail, **extra):
        journal.record(**base, outcome=outcome, detail=detail, **extra)
        print(f"[{outcome}] {detail}")
        return outcome

    try:
        bars = broker.completed_daily_bars(cfg.symbol, now)
        if not bars:
            return done("ERROR", "no completed bars returned")
        last = bars[-1]
        if last.closed_at and now - last.closed_at > timedelta(
            hours=cfg.max_bar_age_hours
        ):
            return done(
                "ERROR",
                f"stale data: last candle closed {last.closed_at.isoformat()}",
                bar_date=last.day,
            )

        qty = broker.position_qty(cfg.symbol)
        acct = broker.account()
        open_orders = broker.open_order_count(cfg.symbol)
        signal = evaluate(bars, has_position=qty > 0, cfg=cfg)
    except Exception as e:  # missing data, API failure, bad response: stop and flag
        return done("ERROR", f"{type(e).__name__}: {e}")

    sig = dict(
        bar_date=signal.bar_date, close=signal.close, ma=signal.ma, signal=signal.action
    )
    if signal.action == "HOLD":
        return done("NO_TRADE", signal.reason, **sig)

    blocks = pre_trade_blocks(signal, acct, open_orders, cfg.pause_file.exists(), cfg)
    if blocks:
        return done("BLOCKED", f"{signal.reason}; blocked: {'; '.join(blocks)}", **sig)

    client_order_id = f"{cfg.strategy_version}-{signal.bar_date}-{signal.action}"
    order = (
        dict(notional=buy_notional(acct, cfg))
        if signal.action == "BUY"
        else dict(qty=qty)
    )
    sig.update(client_order_id=client_order_id, **order)
    if journal.already_submitted(client_order_id):
        return done(
            "DUPLICATE", f"order {client_order_id} was already submitted", **sig
        )

    proposal = f"{signal.action} {cfg.symbol} {order} ({signal.reason})"
    if not submit:
        return done("DRY_RUN", f"would {proposal}", **sig)
    if not confirm(f"Submit PAPER order: {proposal}? Type YES to confirm: "):
        return done("DECLINED", f"operator declined: {proposal}", **sig)

    try:
        order_id = broker.submit(cfg.symbol, signal.action, client_order_id, **order)
    except Exception as e:
        return done("ERROR", f"order rejected: {type(e).__name__}: {e}", **sig)
    return done("SUBMITTED", proposal, order_id=order_id, **sig)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="BTC 200D MA paper bot")
    p.add_argument(
        "--submit", action="store_true", help="submit to the Alpaca PAPER account"
    )
    p.add_argument(
        "--yes",
        action="store_true",
        help="skip the confirmation prompt (with --submit)",
    )
    args = p.parse_args(argv)

    from execution.alpaca_paper import AlpacaPaperBroker

    cfg = Config()
    broker = AlpacaPaperBroker(*load_credentials())
    confirm = (
        (lambda _: True)
        if args.yes
        else (lambda prompt: input(prompt).strip() == "YES")
    )
    outcome = run_once(
        cfg,
        broker,
        Journal(cfg.db_path),
        datetime.now(timezone.utc),
        args.submit,
        confirm,
    )
    return 1 if outcome == "ERROR" else 0


if __name__ == "__main__":
    sys.exit(main())
