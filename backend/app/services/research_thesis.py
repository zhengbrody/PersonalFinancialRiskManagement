"""The bull and bear points for one company.

Every sentence is written here, from figures in the fact pack, the valuation
model and the last earnings report. A part with no figure behind it is left out.
When the user asks for it, a model may pick which sentences to show first, by id
and nothing else (``risk_explain.ask_for_choice``).
"""

from __future__ import annotations

from typing import Callable, Optional

from ..schemas.report import ThesisOutput
from . import research_dcf, research_earnings, research_factpack
from ._common import iso_now, safe
from .risk_explain import ask_for_choice

# Part of the cache key. Raise it whenever the rules or the wording change.
THESIS_VERSION = "research-thesis-2"

# id prefix → the list it orders. Ids stay short: the answer has a small budget.
_LANES = {
    "bull": "bull_case",
    "bear": "bear_case",
    "watch": "monitor_next_quarter",
    "ask": "questions_for_management",
}


def _gather(tk: str) -> dict:
    """The same cached engines the page shows, so both give the same figures."""
    return {
        "fp": safe(
            "research.thesis.factpack", lambda: research_factpack.build_fact_pack_cached(tk)
        ),
        "dcf": safe("research.thesis.dcf", lambda: research_dcf.build_dcf(tk)),
        "earn": safe(
            "research.thesis.earnings", lambda: research_earnings.build_earnings_comparison(tk)
        ),
    }


def _usd(x: float) -> str:
    return f"${x:,.2f}" if abs(x) < 10 else f"${x:,.0f}"


class _Case:
    def __init__(self) -> None:
        self.bull: list[str] = []
        self.bear: list[str] = []
        self.debate: Optional[str] = None
        self.changes: list[str] = []
        self.watch: list[str] = []
        self.ask: list[str] = []

    def say(self, good: bool, text: str) -> None:
        (self.bull if good else self.bear).append(text)


def _from_facts(case: _Case, fp) -> None:
    case.bull += [f"{text}." for text in fp.drivers]
    case.bear += [f"{text}." for text in fp.risk_flags]
    v, q, target = fp.valuation, fp.quality, fp.analyst.implied_upside_pct
    if v.band == "rich" and v.pe and v.peer_median_pe:
        if not any(flag.startswith("Rich valuation") for flag in fp.risk_flags):
            case.bear.append(
                f"It trades on a P/E of {v.pe:.0f} against a peer median of {v.peer_median_pe:.0f}."
            )
    if target is not None and target <= -0.01:
        case.bear.append(f"The average analyst target is {-target:.0%} below the price.")
    if v.band:
        case.changes.append("The P/E moving closer to its peers, or further away.")
    if q.operating_margin is not None:
        case.watch.append(f"Operating margin, last reported at {q.operating_margin:.0%}.")
        case.ask.append(
            "Where should the operating margin settle, compared with "
            f"{q.operating_margin:.0%} today?"
        )
    growth = fp.growth.revenue_cagr
    if growth is None:
        growth = fp.growth.revenue_growth_yoy
    if growth is not None and growth < 0:
        case.ask.insert(
            0, f"What is behind the {-growth:.0%} fall in revenue a year, and when should it stop?"
        )
    elif growth:
        case.ask.insert(
            0, f"What is behind revenue growth of {growth:.0%} a year, and can it last?"
        )
    if q.debt_to_equity is not None and q.debt_to_equity > 2:
        case.ask.append(
            f"What is the plan for the debt, now {q.debt_to_equity:.1f} times shareholders' equity?"
        )


def _from_valuation(case: _Case, dcf) -> None:
    values = {s.name: s.implied_value_per_share for s in dcf.scenarios}
    price, base = dcf.current_price, values.get("base")
    if not price or base is None:
        return
    low, high = values.get("bear"), values.get("bull")
    if low is not None and low > price:
        case.bull.append(f"Even our low case, {_usd(low)}, is above the {_usd(price)} price.")
    if high is not None and 0 < high < price:
        case.bear.append(f"Even our high case, {_usd(high)}, is below the {_usd(price)} price.")
    if base <= 0:
        case.debate = (
            "On the figures reported so far, our model gives the shares no positive value. "
            f"The question is what would have to improve to support the {_usd(price)} price."
        )
    else:
        gap = base / price - 1
        case.debate = (
            f"Our base case values the shares at {_usd(base)}, {abs(gap):.0%} "
            f"{'below' if gap < 0 else 'above'} the {_usd(price)} price. The question is whether "
            "growth and margins will be better or worse than the model assumes."
        )
    case.changes.append("Growth or margins moving away from what the valuation model assumes.")


def _from_earnings(case: _Case, latest) -> None:
    for name, change in (("Revenue", latest.revenue_yoy), ("Earnings per share", latest.eps_yoy)):
        if change is None:
            continue
        case.watch.append(f"{name}, after {change:+.0%} from a year earlier in {latest.period}.")
        if abs(change) >= 0.005:
            case.say(
                change > 0,
                f"{name} {'grew' if change > 0 else 'fell'} {abs(change):.0%} from a year "
                f"earlier in {latest.period}.",
            )
    for name, beat, gap in (
        ("Revenue", latest.revenue_beat, latest.revenue_surprise_pct),
        ("Earnings per share", latest.eps_beat, latest.eps_surprise_pct),
    ):
        if beat is not None and gap:
            case.say(
                beat,
                f"{name} {'beat' if beat else 'missed'} the analyst estimate by "
                f"{abs(gap):.1%} in {latest.period}.",
            )


def build_thesis(ticker: str, *, fp=None, dcf=None, earn=None) -> ThesisOutput:
    """The case both ways, from whichever of the three inputs there are."""
    case = _Case()
    if fp is not None:
        _from_facts(case, fp)
    if dcf is not None and dcf.valid:
        _from_valuation(case, dcf)
    if earn is not None and earn.periods:
        _from_earnings(case, earn.periods[0])
    out = ThesisOutput(
        ticker=ticker.strip().upper(),
        generated_at=iso_now(),
        bull_case=case.bull,
        bear_case=case.bear,
        key_debate=case.debate,
        what_would_change_view=case.changes,
        monitor_next_quarter=case.watch,
        questions_for_management=case.ask,
    )
    if not out.bull_case and not out.bear_case and out.key_debate is None:
        out.warnings.append("There is not enough data to make a case either way.")
    return out


def sentences(thesis: ThesisOutput) -> dict[str, str]:
    """Every sentence a model may move, by id. Empty when no list has two."""
    lists = {prefix: getattr(thesis, name) for prefix, name in _LANES.items()}
    if not any(len(items) > 1 for items in lists.values()):
        return {}
    return {
        f"{prefix}_{n}": text
        for prefix, items in lists.items()
        for n, text in enumerate(items, start=1)
    }


def order_thesis(thesis: ThesisOutput, llm_callable: Callable[..., str]) -> ThesisOutput:
    """The same sentences, with the ones the model picked first in each list.
    Any answer that is not a list of our ids leaves the order as it was."""
    found = sentences(thesis)
    choice = (
        ask_for_choice(llm_callable, findings=found, styles=["plain"], caveats={})
        if found
        else None
    )
    if choice is None:
        return thesis
    order = [*choice.order, *(i for i in found if i not in choice.order)]
    return thesis.model_copy(
        update={
            "ai_generated": True,
            **{
                name: [found[i] for i in order if i.startswith(f"{prefix}_")]
                for prefix, name in _LANES.items()
            },
        }
    )
