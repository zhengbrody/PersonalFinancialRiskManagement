"""The one estimate of how far an account sits from a margin call.

Shared by the Risk Report's margin buffer and the Overview's risk outlook so
the same account can never read "tight" in one place and "comfortable" in
another. Uses a generic flat maintenance requirement: a broker's real rules can
be higher and differ per security.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

# Reg-T style minimum; illustrative, because broker requirements vary.
MAINTENANCE_FRACTION = 0.25

CushionStatus = Literal["none", "comfortable", "tight", "call_risk", "n/a"]


@dataclass(frozen=True)
class MarginCushion:
    maintenance_requirement: float
    buffer_usd: float  # equity above the maintenance line; negative = below it
    status: CushionStatus
    # Fraction every holding could fall together before equity meets the line.
    # <= 0 means already at or below it; >= 1 means cash alone covers the loan.
    # None when there is no loan or nothing that can fall.
    decline_to_call: Optional[float]


def margin_cushion(
    *, securities: float, net_equity: float, margin_loan: Optional[float]
) -> MarginCushion:
    """Distance to the maintenance line for one account.

    ``securities`` excludes cash: cash neither falls in price nor carries a
    maintenance requirement. After a fall ``d`` the equity is
    ``net_equity - securities*d`` and the requirement is
    ``m * securities * (1 - d)``; they meet at
    ``d = (net_equity - m*securities) / ((1 - m) * securities)``.
    """
    requirement = MAINTENANCE_FRACTION * securities
    buffer = net_equity - requirement
    has_loan = margin_loan is not None and margin_loan > 0
    if not has_loan or securities <= 0:
        return MarginCushion(requirement, buffer, "n/a" if has_loan else "none", None)
    return MarginCushion(
        maintenance_requirement=requirement,
        buffer_usd=buffer,
        status=_status(buffer / securities),
        decline_to_call=buffer / ((1 - MAINTENANCE_FRACTION) * securities),
    )


def _status(buffer_share: float) -> CushionStatus:
    if buffer_share > 0.20:
        return "comfortable"
    if buffer_share > 0.10:
        return "tight"
    return "call_risk"
