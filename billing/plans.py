"""
The plan catalogue and the limits it implies.

Only verified answers are billed: abstentions, retrieval, ingestion and
receipt verification are free. Developer is hard-capped (no card on file);
Starter and Pro bill overage per verified answer through a Stripe meter.
A verified answer costs roughly $0.001 to $0.002 to serve (model plus
embeddings), so the overage rates keep a healthy margin at low prices.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Dict, Optional, Tuple

UNLIMITED = None


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    monthly_price_usd: Optional[int]            # None = contact sales
    included_answers: Optional[int]             # per billing period; None = unlimited / contract
    overage_usd: Optional[float]                # per verified answer beyond the allowance; None = hard cap
    connectors: Optional[int]
    members: Optional[int]
    features: Dict[str, bool] = field(default_factory=dict)
    blurb: str = ""
    self_serve: bool = True

    def public(self) -> dict:
        return asdict(self)


PLANS: Dict[str, Plan] = {
    "developer": Plan(
        "developer", "Developer", 0, 1_000, None, connectors=1, members=3,
        features={"webhooks": False, "live_web_sources": True, "anchoring": False},
        blurb="Build and evaluate. Every source type, signed receipts, drift alerts in the console."),
    "starter": Plan(
        "starter", "Starter", 29, 5_000, 0.008, connectors=3, members=5,
        features={"webhooks": True, "live_web_sources": True, "anchoring": False},
        blurb="Your first production use case: verified answers in your product or agent, drift webhooks."),
    "pro": Plan(
        "pro", "Pro", 99, 25_000, 0.005, connectors=10, members=20,
        features={"webhooks": True, "live_web_sources": True, "anchoring": True},
        blurb="Several products or agents on one provenance layer, on-chain receipt anchoring."),
    "enterprise": Plan(
        "enterprise", "Enterprise", None, UNLIMITED, None, connectors=UNLIMITED, members=UNLIMITED,
        features={"webhooks": True, "live_web_sources": True, "anchoring": True},
        blurb="Custom volume, private deployment, custom connectors, SLAs and security review.", self_serve=False),
}
PAID_SELF_SERVE = ("starter", "pro")
# Plan keys used before the price change map onto their successors.
LEGACY_PLANS = {"team": "starter", "business": "pro"}


def plan_for(key: Optional[str]) -> Plan:
    key = LEGACY_PLANS.get(key or "", key)
    return PLANS.get(key or "developer", PLANS["developer"])


def calendar_period(now: datetime) -> Tuple[datetime, datetime]:
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start, end


def usage_period(tenant, now: datetime) -> Tuple[datetime, datetime]:
    """The subscription's current period when Stripe has told us one that contains now; else the calendar month."""
    if tenant.current_period_start and tenant.current_period_end and \
            tenant.current_period_start <= now < tenant.current_period_end:
        return tenant.current_period_start, tenant.current_period_end
    return calendar_period(now)
