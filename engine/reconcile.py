"""State reconciliation on startup (E4-US6).

Before trading, compare what the books say we hold with what the venue says we
hold. The engine only resumes when they match, so a crash between "swap sent" and
"fill recorded" can never lead to the same order being sent twice.
"""

from engine.portfolio import Portfolio


def expected_balances(portfolio: Portfolio, quote_asset: str) -> dict[str, float]:
    """Assets the books believe the wallet holds: base positions and quote cash."""
    out: dict[str, float] = {quote_asset: 0.0}
    for book in portfolio.books.values():
        out[quote_asset] += book.cash
        for pair, qty in book.positions.items():
            base = pair.split("/")[0]
            out[base] = out.get(base, 0.0) + qty
    return out


def reconcile(
    expected: dict[str, float],
    actual: dict[str, float],
    quote_asset: str,
    base_assets: set[str],
    rel_tol: float = 0.005,
    abs_tol: float = 1e-6,
) -> list[str]:
    """Mismatch descriptions; an empty list means it is safe to resume.

    Each traded base asset must match within tolerance. The quote asset must be
    *at least* what the books expect: the wallet may hold extra, unallocated cash,
    but never less than the strategies think they can spend.
    """
    problems = []
    for asset in sorted(base_assets | {quote_asset}):
        want, have = expected.get(asset, 0.0), actual.get(asset, 0.0)
        tol = max(abs_tol, abs(want) * rel_tol)
        short = have + tol < want
        if asset == quote_asset and not short:
            continue
        if short or abs(have - want) > tol:
            problems.append(f"{asset}: books expect {want:.6f}, venue has {have:.6f}")
    return problems
