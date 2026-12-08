from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from typing import Dict, List, Optional, Tuple


VALID_CATEGORIES = ("stay", "food", "transport", "activities", "shopping", "other")
VALID_TRAVEL_MODES = ("car", "bus", "train", "flight", "bike", "walking")
VALID_SPLIT_TYPES = ("equal", "exact")


def to_cents(amount: float | int | str | Decimal) -> int:
    """Convert a currency amount to integer cents/paise deterministically."""
    try:
        d = Decimal(str(amount))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid monetary amount: {amount}") from exc
    if not d.is_finite():
        raise ValueError(f"Amount must be finite: {amount}")
    quantized = d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return int(quantized * 100)


def from_cents(cents: int) -> float:
    """Convert integer cents/paise to a 2-decimal float."""
    return round(cents / 100.0, 2)


def _normalize_date_str(dt_str: str) -> str:
    """Extract YYYY-MM-DD from an ISO date or datetime string."""
    return dt_str.strip()[:10]


def is_member_eligible(
    joined_at: str,
    left_at: Optional[str],
    expense_date: str,
) -> Tuple[bool, Optional[str]]:
    """
    Determine whether a member is eligible by default for an expense on `expense_date`.
    Returns (eligible, reason_if_excluded).

    Rule:
    - A person who joins on Day 3 is NOT automatically charged for Day 1 or Day 2.
    - A person who leaves on Day 4 is NOT automatically charged for expenses after Day 4.
    - Comparing YYYY-MM-DD ensures same-day expenses are included by default.
    """
    exp_day = _normalize_date_str(expense_date)
    join_day = _normalize_date_str(joined_at)
    if exp_day < join_day:
        return False, f"Joined on {join_day} (after expense date {exp_day})"

    if left_at:
        leave_day = _normalize_date_str(left_at)
        if exp_day > leave_day:
            return False, f"Left on {leave_day} (before expense date {exp_day})"

    return True, None


def compute_equal_splits(total_cents: int, participant_ids: List[str]) -> Dict[str, int]:
    """
    Split `total_cents` equally among `participant_ids`.
    Handles remainder cents deterministically so sum(splits) == total_cents ALWAYS.
    """
    if total_cents <= 0:
        raise ValueError("Expense amount must be greater than zero.")
    unique_ids = list(dict.fromkeys(participant_ids))
    if not unique_ids:
        raise ValueError("At least one participant is required for a split.")

    n = len(unique_ids)
    base = total_cents // n
    remainder = total_cents % n

    splits: Dict[str, int] = {}
    for idx, member_id in enumerate(unique_ids):
        splits[member_id] = base + (1 if idx < remainder else 0)
    return splits


def validate_exact_splits(total_cents: int, exact_splits_cents: Dict[str, int]) -> Dict[str, int]:
    """
    Validate that exact split amounts are non-negative and sum strictly to `total_cents`.
    """
    if total_cents <= 0:
        raise ValueError("Expense amount must be greater than zero.")
    if not exact_splits_cents:
        raise ValueError("At least one participant is required for exact split.")

    cleaned: Dict[str, int] = {}
    for member_id, amt in exact_splits_cents.items():
        if amt < 0:
            raise ValueError("Split amounts cannot be negative.")
        if amt > 0:
            cleaned[member_id] = int(amt)

    if not cleaned:
        raise ValueError("At least one participant must have a positive split amount.")

    total_assigned = sum(cleaned.values())
    if total_assigned != total_cents:
        diff = from_cents(total_cents - total_assigned)
        raise ValueError(
            f"Exact split amounts sum to {from_cents(total_assigned):.2f}, "
            f"which does not match expense total {from_cents(total_cents):.2f} "
            f"(difference: {diff:+.2f})."
        )
    return cleaned


@dataclass
class SettlementTransfer:
    from_member_id: str
    to_member_id: str
    amount_cents: int


def compute_balances_and_settlement(
    members: List[dict],
    expenses: List[dict],
) -> dict:
    """
    Deterministic computation of:
    - per-member paid, consumed, and net balance
    - total trip spend & per-person spend
    - category-wise breakdown
    - day-wise spending trend
    - minimal settlement plan (greedy min-cash-flow in integer cents)
    """
    paid_map: Dict[str, int] = {m["id"]: 0 for m in members}
    consumed_map: Dict[str, int] = {m["id"]: 0 for m in members}
    category_map: Dict[str, int] = {cat: 0 for cat in VALID_CATEGORIES}
    day_map: Dict[str, Dict[str, int]] = {}

    total_spend_cents = 0

    for exp in expenses:
        amount_cents = int(exp["amount_cents"])
        payer_id = exp["paid_by_member_id"]
        category = exp["category"] if exp["category"] in category_map else "other"
        day = _normalize_date_str(exp["expense_date"])

        total_spend_cents += amount_cents
        paid_map[payer_id] = paid_map.get(payer_id, 0) + amount_cents
        category_map[category] = category_map.get(category, 0) + amount_cents

        if day not in day_map:
            day_map[day] = {"amount_cents": 0, "count": 0}
        day_map[day]["amount_cents"] += amount_cents
        day_map[day]["count"] += 1

        for split in exp.get("splits", []):
            mid = split["member_id"]
            share = int(split["amount_cents"])
            consumed_map[mid] = consumed_map.get(mid, 0) + share

    member_balances = []
    creditors: List[List] = []
    debtors: List[List] = []

    for m in members:
        mid = m["id"]
        paid = paid_map.get(mid, 0)
        consumed = consumed_map.get(mid, 0)
        net = paid - consumed
        member_balances.append(
            {
                "member_id": mid,
                "name": m["name"],
                "role": m["role"],
                "status": m["status"],
                "joined_at": m["joined_at"],
                "left_at": m.get("left_at"),
                "paid_cents": paid,
                "consumed_cents": consumed,
                "net_cents": net,
                "paid": from_cents(paid),
                "consumed": from_cents(consumed),
                "net": from_cents(net),
            }
        )
        if net > 0:
            creditors.append([mid, net])
        elif net < 0:
            debtors.append([mid, -net])

    # Sort descending by amount, tie-break by id for deterministic output
    creditors.sort(key=lambda x: (-x[1], x[0]))
    debtors.sort(key=lambda x: (-x[1], x[0]))

    settlements: List[dict] = []
    i = 0
    j = 0
    while i < len(debtors) and j < len(creditors):
        d_id, d_amt = debtors[i]
        c_id, c_amt = creditors[j]
        transfer = min(d_amt, c_amt)
        if transfer > 0:
            settlements.append(
                {
                    "from_member_id": d_id,
                    "to_member_id": c_id,
                    "amount_cents": transfer,
                    "amount": from_cents(transfer),
                }
            )
        debtors[i][1] -= transfer
        creditors[j][1] -= transfer
        if debtors[i][1] == 0:
            i += 1
        if creditors[j][1] == 0:
            j += 1

    member_count = max(len(members), 1)
    per_person_avg_cents = round(total_spend_cents / member_count)

    category_breakdown = [
        {
            "category": cat,
            "amount_cents": category_map[cat],
            "amount": from_cents(category_map[cat]),
            "percentage": round((category_map[cat] / total_spend_cents) * 100, 1)
            if total_spend_cents > 0
            else 0.0,
        }
        for cat in VALID_CATEGORIES
    ]

    day_wise_trend = [
        {
            "date": day,
            "amount_cents": info["amount_cents"],
            "amount": from_cents(info["amount_cents"]),
            "count": info["count"],
        }
        for day, info in sorted(day_map.items())
    ]

    return {
        "total_spend_cents": total_spend_cents,
        "total_spend": from_cents(total_spend_cents),
        "per_person_avg_cents": per_person_avg_cents,
        "per_person_avg": from_cents(per_person_avg_cents),
        "member_balances": member_balances,
        "category_breakdown": category_breakdown,
        "day_wise_trend": day_wise_trend,
        "settlements": settlements,
    }
