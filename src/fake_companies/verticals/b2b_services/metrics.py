"""B2B services driver -> affected-MetricFlow-metrics map (ground-truth honesty).

Names must match ``dbt/b2b_services/models/semantic/metrics.yml``. Stage-gate
entries use the canonical stage names (lead/qualified/proposal/negotiation);
a scenario inventing other stage names falls back to the bookings tail.
"""

from __future__ import annotations

from ..base import RootLabel, RootRule, resolve_root

_DRIVER_METRICS: list[tuple[str, list[str]]] = [
    (
        "leads.",
        [
            "leads",
            "qualified_deals",
            "proposals_sent",
            "negotiations",
            "deals_won",
            "bookings",
            "invoiced_revenue",
            "open_deals",
            "open_pipeline_value",
        ],
    ),
    (
        "stage_conversion.lead",
        [
            "qualified_deals",
            "proposals_sent",
            "negotiations",
            "deals_won",
            "win_rate",
            "bookings",
            "invoiced_revenue",
        ],
    ),
    (
        "stage_conversion.qualified",
        ["proposals_sent", "negotiations", "deals_won", "win_rate", "bookings", "invoiced_revenue"],
    ),
    (
        "stage_conversion.proposal",
        ["negotiations", "deals_won", "win_rate", "bookings", "invoiced_revenue"],
    ),
    (
        "stage_conversion.negotiation",
        ["deals_won", "win_rate", "bookings", "invoiced_revenue"],
    ),
    # A price change reprices the open deals as well as the wins: the mean
    # value of an open deal moves with it (measured, three seeds:
    # discounting_creep -15.7%, rate_card_increase +11.0%, every seed moved)
    # and the open deal count does not move at all. Neither a stall nor a
    # lead cut moves the mean materially, so neither lists it: legal_backlog
    # -0.3% +/- 0.15 (ten seeds), outbound_team_turnover +2.8% +/- 3.1 (ten
    # seeds, open), spring_inbound_miss -1.1% and referral_partner_exit
    # +0.04% (three seeds, open). They move open_pipeline_value through the
    # count.
    (
        "deal_size",
        [
            "avg_deal_size",
            "bookings",
            "invoiced_revenue",
            "avg_open_deal_value",
            "open_pipeline_value",
        ],
    ),
    # Slower stages hold deals back: while the scale is up, everything that
    # happens at a stage exit lands later, so the stage counts, wins, bookings
    # and invoicing all dip in the window (measured on Meridian at x1.6:
    # bookings -32%, deals_won -31%, negotiations -30%, proposals_sent -15%,
    # invoiced_revenue -13%) while open deals pile up and age (pipeline age
    # +10% over the window, onset about five days in; the cycle on wins +15%,
    # onset about three weeks in, because it is measured on the late closes).
    # First of all, the open pipeline's exit rate (closes over the deals open
    # to close) falls: -17% to -20% in the stall's first week, in every seed.
    (
        "cycle_time_scale",
        [
            "deal_exit_rate",
            "closed_deals",
            "deal_days_at_risk",
            "pipeline_age_days",
            "open_deal_age_days",
            "sales_cycle_days",
            "open_deals",
            "open_pipeline_value",
            "proposals_sent",
            "negotiations",
            "deals_won",
            "bookings",
            "invoiced_revenue",
        ],
    ),
    # A delivery slowdown pushes balance invoices (issued at delivery) later:
    # invoicing and the cash behind it dip with bookings untouched.
    ("delivery_time_scale", ["invoiced_revenue", "collected_cash"]),
]


# Driver -> root: the first metric a rate anomaly on the driver moves, the
# dimension its own member is a value of, and the segment dims the entity
# builder honors (only the stage gates read a segment). A stage gate roots at
# the count of deals reaching the *next* stage; a scenario with other stage
# names falls back to deals_won, the end of the funnel. A slower cycle roots at
# deal_exit_rate, the share of the open pipeline that closes (closed_deals over
# the deals open at the start of the day): a stall is deals leaving more
# slowly, and the exit rate moves in the stall's first week in every seed.
# Its name is the node Breakdown derives for a Form R stock
# (`accumulates: {exit_rate: deal_exit_rate}` on open_deals), so a tree that
# declares the identity carries the root by name. Two alternates are right
# answers for a tree that does not: open_deals, which piles up at once (+11%
# over the window), and pipeline_age_days, the cycle time measured on the
# pipeline, which first dips (the deals held back are young) and then climbs.
# sales_cycle_days (over the week's wins) is not one: it has no value in a
# week without a win and moves weeks later.
_STAGE_SEGMENT = {"source": "source", "industry": "industry", "size_tier": "size_tier"}
_ROOTS: list[RootRule] = [
    ("leads.", "leads", "source", {}),
    ("stage_conversion.lead", "qualified_deals", None, _STAGE_SEGMENT),
    ("stage_conversion.qualified", "proposals_sent", None, _STAGE_SEGMENT),
    ("stage_conversion.proposal", "negotiations", None, _STAGE_SEGMENT),
    ("stage_conversion.negotiation", "deals_won", None, _STAGE_SEGMENT),
    ("stage_conversion.", "deals_won", None, _STAGE_SEGMENT),
    ("deal_size", "avg_deal_size", None, {}),
    ("cycle_time_scale", ("deal_exit_rate", "open_deals", "pipeline_age_days"), None, {}),
    ("delivery_time_scale", "invoiced_revenue", None, {}),
]


# Metrics that are levels, not flows: over a week or a month take the last
# day, do not add the days up. (The semantic YAML cannot express this.)
STOCK_METRICS: frozenset[str] = frozenset(
    {"open_deals", "open_pipeline_value", "open_deal_age_days"}
)


def affected_metrics_for_driver(driver: str) -> list[str]:
    for prefix, metrics in _DRIVER_METRICS:
        if prefix.endswith(".") and driver.startswith(prefix):
            return metrics
        if not prefix.endswith(".") and driver == prefix:
            return metrics
    return ["bookings"]  # every B2B driver ultimately feeds bookings


def root_label_for_driver(driver: str, segment: dict[str, str] | None = None) -> RootLabel:
    return resolve_root(_ROOTS, driver, segment)
