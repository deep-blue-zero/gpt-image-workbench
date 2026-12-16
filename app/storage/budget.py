"""Common guard for Standard reservations, complete Batch plans and resumed uploads."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Iterable

from app.config import Settings

Budget = Settings | float | None


class BudgetError(ValueError):
    pass


def check_budget(
    db: sqlite3.Connection,
    month: str,
    budget: Budget,
    proposed: Iterable[tuple[str, float | None]],
    *,
    prior_month: bool = False,
) -> None:
    """Caller holds the writer lock through insertion so parallel requests see reservations."""
    if budget is None:
        return
    additions = list(proposed)
    if isinstance(budget, Settings):
        limits = {
            "openai": budget.openai_monthly_limit_usd,
            "google": budget.google_monthly_limit_usd,
            None: budget.monthly_budget_usd if budget.spending_guard else None,
        }
    else:
        # Pre-provider callers passed a single limit in USD.
        limits = {None: budget}
    for provider, limit in limits.items():
        if limit is None:
            continue
        amounts = [usd for owner, usd in additions if provider is None or owner == provider]
        if not amounts:
            continue
        if prior_month:
            raise BudgetError(
                "Spending guard blocked this unsubmitted reservation from another month. "
                "Cancel it locally and preview again to reserve against this month's budget."
            )
        scope = {"google": "Google", "openai": "OpenAI", None: "combined"}[provider]
        spent, unknown = db.execute(
            """SELECT COALESCE(SUM(cost), 0), SUM(cost IS NULL OR cost < 0) FROM (
                SELECT COALESCE(calculated_cost, estimated_cost) AS cost FROM requests
                WHERE local_month=? AND (? IS NULL OR provider=?)
            )""",
            (month, provider, provider),
        ).fetchone()
        if unknown or any(value is None or not math.isfinite(value) or value < 0 for value in amounts):
            raise BudgetError(
                f"Spending guard blocked an unresolved {scope} cost. Review Usage & Costs before submitting."
            )
        amount = math.fsum(amounts)
        if not math.isfinite(limit) or not math.isfinite(spent) or spent + amount > limit + 1e-9:
            raise BudgetError(
                f"Spending guard blocked this request because ${spent:.4f} recorded/reserved + ${amount:.4f} "
                f"would exceed this month's ${limit:.2f} local {scope} budget."
            )
