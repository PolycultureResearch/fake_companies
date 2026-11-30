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
    ("deal_size", ["avg_deal_size", "bookings", "invoiced_revenue", "open_pipeline_value"]),
    # Slower stages hold deals back: while the scale is up, everything that
    # happens at a stage exit lands later, so the stage counts, wins, bookings
    # and invoicing all dip in the window (measured on Meridian at x1.6:
    # bookings -32%, deals_won -31%, negotiations -30%, proposals_sent -15%,
    # invoiced_revenue -13%) while open deals pile up and age (pipeline age
    # +10% over the window, onset about five days in; the cycle on wins +15%,
    # onset about three weeks in, because it is measured on the late closes).
    (
        "cycle_time_scale",
        [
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
# pipeline_age_days, the cycle time measured on the open pipeline: it has a
# value every week, where sales_cycle_days (over the week's wins) has none in
# a week without a win and moves weeks later. open_deals is an acceptable
# root too: a stall piles deals up at once (+11% over the window) while their
# mean age first dips (the held deals are young), so a tree may rightly name
# the pile-up before the age.
_STAGE_SEGMENT = {"source": "source", "industry": "industry", "size_tier": "size_tier"}
_ROOTS: list[RootRule] = [
    ("leads.", "leads", "source", {}),
    ("stage_conversion.lead", "qualified_deals", None, _STAGE_SEGMENT),
    ("stage_conversion.qualified", "proposals_sent", None, _STAGE_SEGMENT),
    ("stage_conversion.proposal", "negotiations", None, _STAGE_SEGMENT),
    ("stage_conversion.negotiation", "deals_won", None, _STAGE_SEGMENT),
    ("stage_conversion.", "deals_won", None, _STAGE_SEGMENT),
    ("deal_size", "avg_deal_size", None, {}),
    ("cycle_time_scale", ("pipeline_age_days", "open_deals"), None, {}),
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
