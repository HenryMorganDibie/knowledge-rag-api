"""
The plan catalogue and the limits it implies.

Only verified answers are billed: abstentions, retrieval, ingestion and
receipt verification are free. Developer is hard-capped (no card on file);
Team and Business bill overage per verified answer through a Stripe meter.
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
    "team": Plan(
        "team", "Team", 299, 10_000, 0.02, connectors=5, members=25,
        features={"webhooks": True, "live_web_sources": True, "anchoring": False},
        blurb="One production use case: verified answers in your product or agent, drift webhooks."),
    "business": Plan(
        "business", "Business", 1_500, 100_000, 0.01, connectors=UNLIMITED, members=UNLIMITED,
        features={"webhooks": True, "live_web_sources": True, "anchoring": True},
        blurb="Several teams and agents on one provenance layer, on-chain receipt anchoring."),
    "enterprise": Plan(
        "enterprise", "Enterprise", None, UNLIMITED, None, connectors=UNLIMITED, members=UNLIMITED,
        features={"webhooks": True, "live_web_sources": True, "anchoring": True},
        blurb="From $40,000 a year: private deployment, custom connectors, SLAs, security review.", self_serve=False),
}
PAID_SELF_SERVE = ("team", "business")


def plan_for(key: Optional[str]) -> Plan:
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
