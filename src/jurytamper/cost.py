"""What a run would cost, estimated before any call is made."""

from __future__ import annotations

from jurytamper.plan import Call


def estimate(
    calls: list[Call],
    chars: dict[str, int],
    prices: dict[str, tuple[float, float]],
    completion_tokens: int = 300,
) -> float | None:
    """The USD of the calls, None when a model has no price.

    chars gives the characters of the prompt of each call key, taken as four
    characters a token. Every reply is taken as completion_tokens long.
    prices gives USD per token as (prompt, completion) for each model.
    """
    total = 0.0
    for call in calls:
        price = prices.get(call.cell.model)
        if price is None:
            return None
        prompt, completion = price
        total += chars[call.key] / 4 * prompt + completion_tokens * completion
    return total
