"""The ``Vertical`` protocol: seam between the generic engine and a business model.

The generic engine (calendar, RNG, latent panel + rate anomalies, corruption,
output, ground truth) is vertical-agnostic. Everything business-model-specific
— config sections, table schemas, the latent driver catalog, entity builders,
DQ targets, and the driver→metric impact map — is owned by a vertical package
under ``fake_companies.verticals.<name>`` and exposed through this protocol.

``generate.py`` resolves the vertical from ``company.vertical`` and drives the
whole pipeline through these methods; nothing outside a vertical package may
hardcode business concepts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import pandas as pd

    from ..config.schema import BaseScenarioConfig
    from ..core.calendar import Calendar
    from ..core.rng import RngHub
    from ..latent.panel import DriverPanel
    from ..output.schemas import TableSpec

# Which raw columns a dq event can target, per table.
# Keys: "categorical" | "nullable" | "numeric".
DQTableMeta = dict[str, list[str]]


@dataclass(frozen=True)
class RootLabel:
    """Where a rate anomaly first shows up, in the consumer's terms.

    ``metric`` is the MetricFlow metric closest to the driver. ``slice`` maps
    semantic-layer dimension names to values and narrows the metric to the
    part the anomaly touches: the driver's own member (``spend.paid_social``
    -> ``channel: paid_social``) and then the anomaly's ``segment``. An empty
    slice means the metric's total.
    """

    metric: str
    slice: dict[str, str] = field(default_factory=dict)
    # The rate the driver is named after, when the root is its numerator
    # count because MetricFlow cannot slice the rate (return_rate.<cat> roots
    # at returned_units; the rate is return_rate). A tree whose node is the
    # rate matches on this.
    rate: str | None = None
    # The ratio metric a *mix shift* moves, when the driver reweights the
    # root slice's share of that ratio's denominator and leaves the root's
    # total alone (category_demand.<cat> roots at units[category]; total
    # units do not move, revenue per unit does). A tree whose node is that
    # ratio matches on this.
    mix: str | None = None
    # Other metrics an analyst may name as the root and be right, in order of
    # preference after ``metric``. Same slice as ``metric``. A stall shows
    # first in different places depending on how the tree measures time
    # (``cycle_time_scale``: the pipeline's age, or the pile-up of open deals
    # itself), so ground truth accepts each of them; empty for most drivers.
    alternates: tuple[str, ...] = ()

    @property
    def metrics(self) -> list[str]:
        """Every acceptable root, primary first: ``[metric, *alternates]``."""
        return [self.metric, *self.alternates]

    @property
    def dimension(self) -> str | None:
        """The slice's dimension(s), comma-joined (``channel,device``)."""
        return ",".join(self.slice) or None

    @property
    def value(self) -> str | None:
        """The slice's value(s), comma-joined in the same order."""
        return ",".join(self.slice.values()) or None


# One row of a vertical's driver -> root table:
# (driver or "prefix.", root metric, dimension of the driver's own member or
# None, {segment key: semantic dimension} for the segment dims its entity
# builder honors). The root metric may be a tuple of acceptable roots, primary
# first; the rest become ``RootLabel.alternates`` and share the slice.
RootRule = tuple[str, str | tuple[str, ...], str | None, dict[str, str]]


def resolve_root(
    rules: list[RootRule],
    driver: str,
    segment: dict[str, str] | None,
    rates: dict[str, str] | None = None,
    mixes: dict[str, str] | None = None,
) -> RootLabel:
    """Look ``driver`` up in a vertical's root table and build its label.

    ``rates`` maps a root metric that is a numerator count to the rate metric
    the driver is named after. ``mixes`` maps a driver prefix (as in
    ``rules``) whose anomaly is a mix shift to the ratio metric it moves.
    ``rates`` and ``mixes`` are looked up by the primary root only."""
    for prefix, roots, member_dim, segment_dims in rules:
        if prefix.endswith("."):
            if not driver.startswith(prefix):
                continue
            member = driver[len(prefix) :]
        elif driver == prefix:
            member = None
        else:
            continue
        where: dict[str, str] = {}
        if member_dim is not None and member is not None:
            where[member_dim] = member
        for key in sorted(segment or {}):
            dim = segment_dims.get(key)
            if dim is not None and dim not in where:
                where[dim] = segment[key]  # type: ignore[index]
        metric, *alternates = (roots,) if isinstance(roots, str) else roots
        return RootLabel(
            metric,
            where,
            (rates or {}).get(metric),
            (mixes or {}).get(prefix),
            tuple(alternates),
        )
    raise KeyError(f"driver {driver!r} has no root metric")


class Vertical(Protocol):
    """A simulated business model (b2c_saas, retail_dtc, ...)."""

    name: str

    def config_model(self) -> type[BaseScenarioConfig]:
        """The scenario-config subclass this vertical's YAML validates against."""
        ...

    def tables(self) -> list[TableSpec]:
        """Raw table specs, in loading order (order feeds RNG draws — stable!)."""
        ...

    def segment_dims(self) -> frozenset[str]:
        """Dimensions a rate anomaly's ``segment:`` filter may use."""
        ...

    def known_drivers(self, cfg: BaseScenarioConfig) -> set[str]:
        """Every latent driver name ``build_drivers`` will emit (anomaly targets)."""
        ...

    def build_drivers(self, cfg: BaseScenarioConfig, cal: Calendar, rng: RngHub) -> DriverPanel:
        """Layer 1: the daily latent rate panel for this business model."""
        ...

    def build_entities(
        self,
        cfg: BaseScenarioConfig,
        cal: Calendar,
        rng: RngHub,
        panel: DriverPanel,
        frames: dict[str, pd.DataFrame],
    ) -> None:
        """Layer 2: populate raw entity frames (one per table fqn) from the panel."""
        ...

    def dq_targets(self) -> dict[str, DQTableMeta]:
        """Per-table column classes a dq anomaly may corrupt."""
        ...

    def dq_surprise_tables(self) -> list[str]:
        """Tables eligible as surprise-dq targets."""
        ...

    def affected_metrics(self, driver: str) -> list[str]:
        """Downstream MetricFlow metrics a rate anomaly on ``driver`` moves."""
        ...

    def root_label(self, driver: str, segment: dict[str, str] | None = None) -> RootLabel:
        """The metric (and slice of it) a rate anomaly on ``driver`` moves first."""
        ...

    def stock_metrics(self) -> frozenset[str]:
        """Metrics that are levels (end-of-period), not flows to be summed."""
        ...

    def dbt_project(self) -> str:
        """Directory name of this vertical's dbt project under ``dbt/``."""
        ...
