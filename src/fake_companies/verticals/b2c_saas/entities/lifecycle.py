"""Subscription lifecycle: ``app_db.subscriptions`` + ``subscription_events``.

A vectorized monthly-hazard state machine over every signed-up user. Each month
(~24 iterations, all numpy-vectorized over the user cohort) we process trial
conversions/expirations, direct conversions of free non-trial users, then
per-plan churn/upgrade/downgrade on active subs, then resurrection of churned
users. The machine only *emits events*; the spell table is derived from the
event stream afterward.

Engagement coupling (all optional, config-gated, mean-preserving):

- A trial user's conversion probability is the day's ``trial_convert`` rate
  times ``activation_boost^activated * days_boost^days_active`` from their
  realized trial activity (``trial_activity.py`` runs first), renormalized by
  the cohort-wide mean multiplier so the configured rate stays the realized
  mean while the *time variation* — the learnable signal — survives.
- Churn resolves on weekly sub-ticks inside the monthly bucket (compounding
  preserves the configured monthly hazard), and each tick's hazard is scaled
  by its week's mean of ``member_engagement^-gamma_e`` (the shared day driver
  that also scales paid-tier usage) and by ``frailty^-gamma_f`` (inactive
  members churn more), each divided by its realized mean so the configured
  hazard is preserved.

How a paid subscription ends (both end it on a renewal date, the instant a
billing term ends; ``terms.py`` has the calendar arithmetic billing shares):

- Voluntary, cancel at period end. The churn hazard is a cancel *request*
  hazard. A request turns off auto-renew and emits ``cancel_request`` on the
  day it is made. The subscription stays active and paid until its next
  renewal date, where it ends and ``cancel`` is emitted. Between the two it
  cannot change plan. A request whose renewal date is after the timeline has
  no ``cancel`` yet: the subscription is still active at the end of the data.
- Involuntary, payment failure. At each renewal a draw from the ``dunning``
  stream (``lifecycle.dunning_failure_rate``) decides whether every payment
  attempt on the renewal invoice fails. If so the subscription ends on that
  renewal date: ``cancel`` with no ``cancel_request`` before it. Billing reads
  the outcome from the subscription row and writes the failed attempts.

An annual subscriber's request hazard is the plan's monthly hazard times
``annual_churn_multiplier``, and ``annual_renewal_window_share`` of it over a
term is concentrated in the ``annual_renewal_window_days`` before the renewal
(the renewal reminder). The hazard summed over the term is unchanged.

MRR-movement invariant: every event records ``from_plan_id`` / ``to_plan_id`` so
that ``sum(monthly_price(to) - monthly_price(from))`` over all events equals the
final active MRR (movements telescope). Trials carry no MRR (from=to=None), and
a ``cancel_request`` keeps the plan (from=to=the plan), so it moves nothing.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ....core import RngHub
from ....core.calendar import Calendar
from ....latent import DriverPanel
from ....shared._util import timestamps_from_days
from ..config import B2CSaaSScenarioConfig as ScenarioConfig
from .plans import PlanIndex
from .terms import PERIOD_MONTHS, add_months, next_renewal_index
from .trial_activity import TrialStats

_DAYS_PER_MONTH = 30
_NAT = np.datetime64("NaT", "s")

# state codes
_TRIALING = 0
_ACTIVE = 1
_CHURNED = 2  # resurrectable
_EXPIRED = 3  # trial expired, resurrectable
_FREE = 4  # signed up, never trialed; direct-convertible
_ENDING = 5  # paid, end scheduled on a renewal date (cancel requested or payment failed)

_DAYS_PER_YEAR = 365
_NEVER = np.iinfo(np.int64).max  # end month of a subscription that ends after the timeline

# Internal event type for an end by payment failure. It is written out as a
# plain ``cancel``; the reason goes to ``subscriptions.cancel_reason``.
_CANCEL_PAYMENT_FAILED = "cancel:payment_failed"
REASON_VOLUNTARY = "voluntary"
REASON_PAYMENT_FAILED = "payment_failed"


def build_lifecycle(
    cfg: ScenarioConfig,
    cal: Calendar,
    rng: RngHub,
    panel: DriverPanel,
    plan_index: PlanIndex,
    frames: dict[str, pd.DataFrame],
    trial_stats: TrialStats | None = None,
    frailty: np.ndarray | None = None,
) -> None:
    users = frames["app_db.users"]
    gen = rng.stream("lifecycle")
    # Payment-failure draws have their own stream, so the rate can change
    # without moving any draw on the lifecycle stream.
    dunning_gen = rng.stream("dunning")

    if len(users) == 0:
        frames["app_db.subscriptions"] = _empty_subscriptions()
        frames["app_db.subscription_events"] = _empty_events()
        return

    uid = users["user_id"].to_numpy(dtype=np.int64)
    created_day = users["day_index"].to_numpy(dtype=np.int64)
    trial_mask = users["started_trial"].to_numpy(dtype=bool)
    U = len(uid)
    n_days = cal.n_days
    n_months = int(np.ceil(n_days / _DAYS_PER_MONTH))
    created_month = created_day // _DAYS_PER_MONTH

    trial_days = cfg.lifecycle.trial_days
    trial_end_day = np.minimum(created_day + trial_days, n_days - 1)
    # Non-trial users never hit trial resolution.
    trial_end_month = np.where(trial_mask, trial_end_day // _DAYS_PER_MONTH, -1)

    # Realized-engagement conversion multiplier, renormalized to mean 1 over
    # the trial cohort so `trial_convert` remains the true cohort mean and the
    # anomaly magnitudes on it keep their meaning.
    conv_mult = np.ones(U)
    lc = cfg.lifecycle
    if trial_stats is not None and (
        lc.activation_conversion_boost != 1.0 or lc.days_active_conversion_boost != 1.0
    ):
        u0 = uid - 1
        raw = lc.activation_conversion_boost ** trial_stats.activated[u0].astype(
            float
        ) * lc.days_active_conversion_boost ** trial_stats.days_active[u0].astype(float)
        mean = raw[trial_mask].mean() if trial_mask.any() else 1.0
        if mean > 0:
            conv_mult = raw / mean

    # Churn coupling (see module docstring). The engagement side is a daily
    # scale array consumed by the weekly churn sub-ticks in `_apply_hazards` —
    # each tick's hazard rides its own week's mean of this. Each multiplier is
    # divided by its own realized mean (over days / over users), so the
    # configured hazard is preserved.
    gamma_e = lc.churn_engagement_gamma
    gamma_f = lc.churn_frailty_gamma
    churn_day_scale = None
    if gamma_e:
        raw = panel.get("member_engagement") ** (-gamma_e)
        churn_day_scale = raw / raw.mean()
    churn_frailty = np.ones(U)
    if gamma_f and frailty is not None:
        raw_f = frailty[uid - 1] ** (-gamma_f)
        churn_frailty = raw_f / raw_f.mean()

    # Paid-plan sampling helpers.
    paid_names = list(cfg.plans.plan_mix)
    paid_p = np.array([cfg.plans.plan_mix[n] for n in paid_names], dtype=float)
    paid_p /= paid_p.sum()
    annual_share = cfg.plans.annual_share

    # Per-user state.
    st = np.where(trial_mask, _TRIALING, _FREE).astype(np.int8)
    plan_id = np.zeros(U, dtype=np.int64)
    started_month = np.full(U, -1, dtype=np.int64)
    spell_no = np.zeros(U, dtype=np.int64)
    # Billing terms of the current paid spell: its paid start, its term length
    # in months, the index of the next renewal the dunning step has not seen,
    # and (once an end is scheduled) the 30-day bucket the end falls in.
    terms = _Terms(
        base=np.datetime64(cal.start, "s"),
        n_days=n_days,
        start_ts=np.full(U, _NAT),
        period_m=np.ones(U, dtype=np.int64),
        k_next=np.ones(U, dtype=np.int64),
        end_month=np.full(U, _NEVER, dtype=np.int64),
    )
    max_pid = max(r.plan_id for r in plan_index.rows)
    period_lut = np.ones(max_pid + 1, dtype=np.int64)
    for r in plan_index.rows:
        period_lut[r.plan_id] = PERIOD_MONTHS[r.billing_period]

    def activate(
        idx: np.ndarray, pid: np.ndarray, m: int, day: np.ndarray, etype: str, same_day_floor=None
    ) -> None:
        sec = gen.integers(0, 86400, size=len(idx))
        if same_day_floor is not None:
            sec = same_day_floor(idx, day, sec)
        plan_id[idx] = pid
        st[idx] = _ACTIVE
        started_month[idx] = m
        terms.start_ts[idx] = timestamps_from_days(cal.start, day, sec)
        terms.period_m[idx] = period_lut[pid]
        terms.k_next[idx] = 1
        terms.end_month[idx] = _NEVER
        ev.add(uid[idx], spell_no[idx], etype, 0, pid, day, sec)

    # trial_start events for trial starters (spell 0), at created_at.
    ev = _EventBuffer()
    trial_start_sec = np.zeros(U, dtype=np.int64)
    if trial_mask.any():
        t_idx = np.flatnonzero(trial_mask)
        trial_start_sec[t_idx] = gen.integers(0, 86400, size=len(t_idx))
        ev.add(
            uid[t_idx],
            spell_no[t_idx],
            "trial_start",
            0,
            0,
            created_day[t_idx],
            trial_start_sec[t_idx],
        )

    def after_trial_start(idx: np.ndarray, day: np.ndarray, sec: np.ndarray) -> np.ndarray:
        # A trial that starts in the last `trial_days` of the timeline resolves
        # on the last day, which can be the day it started. Its convert or
        # expire then comes after its start, not at any second of that day.
        same_day = day == created_day[idx]
        return np.where(same_day, np.minimum(np.maximum(sec, trial_start_sec[idx] + 1), 86399), sec)

    churn_names = list(cfg.lifecycle.monthly_churn)

    for m in range(n_months):
        dm = min(m * _DAYS_PER_MONTH + 15, n_days - 1)

        # A subscription that ended in an earlier bucket is churned from here
        # on, so its user can resurrect.
        st[(st == _ENDING) & (terms.end_month < m)] = _CHURNED

        # --- A) trial resolution for trials ending this month --------------- #
        ending = (st == _TRIALING) & (trial_end_month == m)
        if ending.any():
            idx = np.flatnonzero(ending)
            conv_p = np.clip(
                panel.get("trial_convert")[trial_end_day[idx]] * conv_mult[idx], 0.0, 0.999
            )
            convert = gen.random(len(idx)) < conv_p
            conv_idx = idx[convert]
            exp_idx = idx[~convert]

            if len(conv_idx):
                pid = _sample_plan(gen, plan_index, paid_names, paid_p, annual_share, len(conv_idx))
                activate(
                    conv_idx, pid, m, trial_end_day[conv_idx], "trial_convert", after_trial_start
                )
            if len(exp_idx):
                st[exp_idx] = _EXPIRED
                ev.add(
                    uid[exp_idx],
                    spell_no[exp_idx],
                    "trial_expire",
                    0,
                    0,
                    trial_end_day[exp_idx],
                    after_trial_start(
                        exp_idx, trial_end_day[exp_idx], gen.integers(0, 86400, size=len(exp_idx))
                    ),
                )

        # --- A2) direct conversion of free non-trial users ------------------- #
        # The third way into a paid plan: no trial, a monthly hazard instead.
        free = (st == _FREE) & (created_month < m)
        if free.any():
            idx = np.flatnonzero(free)
            p = panel.get("direct_convert")[dm]
            if p > 0:
                direct = gen.random(len(idx)) < p
                d_idx = idx[direct]
                if len(d_idx):
                    pid = _sample_plan(
                        gen, plan_index, paid_names, paid_p, annual_share, len(d_idx)
                    )
                    day = _month_day(gen, m, n_days, len(d_idx))
                    activate(d_idx, pid, m, day, "direct_convert")

        # --- B0) renewals due by the end of this bucket: payment failure ----- #
        _apply_dunning(
            dunning_gen, lc.dunning_failure_rate, terms, st, plan_id, m, uid, spell_no, ev
        )

        # --- B) monthly hazards on subs active before this month ------------ #
        active = (st == _ACTIVE) & (started_month < m)
        if active.any():
            _apply_hazards(
                gen,
                cfg,
                panel,
                plan_index,
                churn_names,
                active,
                st,
                plan_id,
                m,
                dm,
                n_days,
                uid,
                spell_no,
                ev,
                terms,
                churn_frailty,
                churn_day_scale,
            )

        # --- C) resurrection of churned/expired users ----------------------- #
        resurrectable = (st == _CHURNED) | (st == _EXPIRED)
        if resurrectable.any():
            idx = np.flatnonzero(resurrectable)
            res_p = panel.get("resurrect")[dm]
            resurrect = gen.random(len(idx)) < res_p
            res_idx = idx[resurrect]
            if len(res_idx):
                spell_no[res_idx] += 1
                pid = _sample_plan(gen, plan_index, paid_names, paid_p, annual_share, len(res_idx))
                day = _month_day(gen, m, n_days, len(res_idx))
                activate(res_idx, pid, m, day, "resurrect")

    events_df = ev.frame(cal)
    frames["app_db.subscription_events"] = _finalize_events(events_df, plan_index)
    frames["app_db.subscriptions"] = _derive_subscriptions(events_df, plan_index, cfg, cal)


def _apply_hazards(
    gen,
    cfg,
    panel,
    plan_index,
    churn_names,
    active,
    st,
    plan_id,
    m,
    dm,
    n_days,
    uid,
    spell_no,
    ev,
    terms,
    churn_scale=None,
    churn_day_scale=None,
):
    idx = np.flatnonzero(active)
    names = np.array([plan_index.row(int(p)).name for p in plan_id[idx]], dtype=object)

    churn_p = np.zeros(len(idx))
    for pname in churn_names:
        churn_p[names == pname] = panel.get(f"churn.{pname}")[dm]
    lc = cfg.lifecycle
    annual = terms.period_m[idx] == PERIOD_MONTHS["annual"]
    churn_p[annual] *= lc.annual_churn_multiplier
    if churn_scale is not None:
        churn_p = np.clip(churn_p * churn_scale[idx], 0.0, 0.999)

    # Annual subscribers decide near the renewal. Their hazard on a day is
    # scaled by `in_scale` inside the window before a renewal date and by
    # `out_scale` on the other days of the term; the two average to 1 over a
    # 365-day term, so the hazard summed over the term is unchanged.
    window = lc.annual_renewal_window_days
    in_scale = lc.annual_renewal_window_share * _DAYS_PER_YEAR / window
    out_scale = (1.0 - lc.annual_renewal_window_share) * _DAYS_PER_YEAR / (_DAYS_PER_YEAR - window)
    a_idx = idx[annual]
    # The renewal dates whose window can reach into this bucket: the next one
    # the dunning step has not passed, and the one before it.
    renewal_days = [
        terms.day_of(add_months(terms.start_ts[a_idx], (terms.k_next[a_idx] - back) * 12))
        for back in (0, 1)
    ]

    # Cancel requests resolve on weekly sub-ticks inside the monthly bucket. The
    # compounded survival over the sub-ticks preserves the configured monthly
    # hazard exactly, while each tick rides its own week's engagement scale
    # (`week_scales`) and its cancels land inside that week — so the weekly
    # churn series the demo tree fits carries real week-grain signal without
    # the timing noise that a weighted day placement injects (measured: that
    # smeared a planted monthly spike into a +1% blended rate change).
    lo = m * _DAYS_PER_MONTH
    churned = np.zeros(len(idx), dtype=bool)
    for w0 in range(0, _DAYS_PER_MONTH, 7):
        w_lo = lo + w0
        w_hi = min(w_lo + 7, lo + _DAYS_PER_MONTH, n_days)
        if w_hi <= w_lo:
            break
        frac = (w_hi - w_lo) / _DAYS_PER_MONTH
        scale = 1.0 if churn_day_scale is None else float(churn_day_scale[w_lo:w_hi].mean())
        term_scale = np.ones(len(idx))
        if len(a_idx):
            in_window = np.zeros(len(a_idx), dtype=np.int64)
            for r_day in renewal_days:
                in_window += np.clip(
                    np.minimum(w_hi, r_day) - np.maximum(w_lo, r_day - window), 0, None
                )
            share_in = in_window / (w_hi - w_lo)
            term_scale[annual] = share_in * in_scale + (1.0 - share_in) * out_scale
        q = 1.0 - (1.0 - np.clip(churn_p * scale * term_scale, 0.0, 0.999)) ** frac
        alive = ~churned
        tick = alive & (gen.random(len(idx)) < q)
        t_idx = idx[tick]
        if len(t_idx):
            day = w_lo + gen.integers(0, w_hi - w_lo, size=len(t_idx))
            sec = gen.integers(0, 86400, size=len(t_idx))
            # The request keeps the plan; the subscription ends at the first
            # renewal after it.
            ev.add(
                uid[t_idx],
                spell_no[t_idx],
                "cancel_request",
                plan_id[t_idx],
                plan_id[t_idx],
                day,
                sec,
            )
            requested_at = timestamps_from_days(terms.base, day, sec)
            k_end = next_renewal_index(terms.start_ts[t_idx], terms.period_m[t_idx], requested_at)
            _schedule_end(terms, t_idx, k_end, "cancel", st, plan_id, uid, spell_no, ev)
            churned |= tick

    # non-churned: move one step along the paid-plan ladder (derived from config,
    # ordered by price). Upgrade -> next tier up; downgrade -> next tier down.
    survive = idx[~churned]
    if len(survive) == 0:
        return
    ladder = plan_index.paid_ladder
    if len(ladder) < 2:
        return  # single paid tier: nowhere to move
    tier_of = {n: i for i, n in enumerate(ladder)}
    tier = np.array([tier_of.get(plan_index.row(int(p)).name, 0) for p in plan_id[survive]])
    can_up = tier < len(ladder) - 1
    can_down = tier > 0
    up_p = panel.get("upgrade")[dm]
    down_p = panel.get("downgrade")[dm]
    upgrade = can_up & (gen.random(len(survive)) < up_p)
    downgrade = can_down & ~upgrade & (gen.random(len(survive)) < down_p)

    for direction, mask, step in (("upgrade", upgrade, 1), ("downgrade", downgrade, -1)):
        for k in np.flatnonzero(mask):
            j = survive[k]
            period = plan_index.row(int(plan_id[j])).billing_period
            to = plan_index.id_for(ladder[tier[k] + step], period)
            ev.add_one(
                uid[j], spell_no[j], direction, int(plan_id[j]), to, *_one_day(gen, m, n_days)
            )
            plan_id[j] = to


class _Terms:
    """Billing terms of each user's current paid spell (arrays indexed like
    the user cohort)."""

    def __init__(self, base, n_days, start_ts, period_m, k_next, end_month):
        self.base = base  # timeline start, datetime64[s]
        self.n_days = n_days
        self.start_ts = start_ts  # paid start
        self.period_m = period_m  # term length in months
        self.k_next = k_next  # next renewal the dunning step has not processed
        self.end_month = end_month  # 30-day bucket the scheduled end falls in

    def seconds_of(self, ts: np.ndarray) -> np.ndarray:
        return (ts - self.base).astype(np.int64)

    def day_of(self, ts: np.ndarray) -> np.ndarray:
        return self.seconds_of(ts) // 86400

    def bucket_end(self, m: int) -> np.datetime64:
        days = min((m + 1) * _DAYS_PER_MONTH, self.n_days)
        return self.base + np.timedelta64(days * 86400, "s")


def _schedule_end(terms, idx, k_end, etype, st, plan_id, uid, spell_no, ev) -> None:
    """End the subscriptions ``idx`` at their renewal ``k_end``. The ``cancel``
    event is emitted when that instant is inside the timeline; a later end
    leaves the subscription active at the end of the data."""
    end_ts = add_months(terms.start_ts[idx], k_end * terms.period_m[idx])
    secs = terms.seconds_of(end_ts)
    day = secs // 86400
    inside = day < terms.n_days
    st[idx] = _ENDING
    terms.end_month[idx] = np.where(inside, day // _DAYS_PER_MONTH, _NEVER)
    e_idx = idx[inside]
    if len(e_idx):
        ev.add(
            uid[e_idx], spell_no[e_idx], etype, plan_id[e_idx], 0, day[inside], secs[inside] % 86400
        )


def _apply_dunning(dunning_gen, p_fail, terms, st, plan_id, m, uid, spell_no, ev) -> None:
    """Passive churn. Every renewal an active subscription reaches before the
    end of bucket ``m`` gets one draw: with probability ``p_fail`` all payment
    attempts on that renewal's invoice fail, and the subscription ends on the
    renewal date. Subscriptions with a cancel request pending are not here:
    they end at the renewal and are not invoiced for it.

    A cancel request drawn later in the bucket, dated before a renewal that
    passed here, still ends the subscription at that renewal. A request can not
    follow a failed renewal, because the failure removes the subscription from
    the active set first.
    """
    bucket_end = terms.bucket_end(m)
    idx = np.flatnonzero(st == _ACTIVE)
    while len(idx):
        renewal_at = add_months(terms.start_ts[idx], terms.k_next[idx] * terms.period_m[idx])
        due = renewal_at < bucket_end
        idx = idx[due]
        if len(idx) == 0:
            break
        failed = dunning_gen.random(len(idx)) < p_fail
        f_idx = idx[failed]
        if len(f_idx):
            _schedule_end(
                terms,
                f_idx,
                terms.k_next[f_idx],
                _CANCEL_PAYMENT_FAILED,
                st,
                plan_id,
                uid,
                spell_no,
                ev,
            )
        idx = idx[~failed]
        terms.k_next[idx] += 1


def _sample_plan(gen, plan_index: PlanIndex, names, probs, annual_share, size) -> np.ndarray:
    name_idx = gen.choice(len(names), size=size, p=probs)
    annual = gen.random(size) < annual_share
    out = np.empty(size, dtype=np.int64)
    for i in range(size):
        nm = names[name_idx[i]]
        period = "annual" if annual[i] and plan_index.has_period(nm, "annual") else "monthly"
        out[i] = plan_index.id_for(nm, period)
    return out


def _month_day(gen, m, n_days, size) -> np.ndarray:
    lo = m * _DAYS_PER_MONTH
    return np.clip(lo + gen.integers(0, _DAYS_PER_MONTH, size=size), 0, n_days - 1)


def _one_day(gen, m, n_days) -> tuple[int, int]:
    lo = m * _DAYS_PER_MONTH
    day = int(np.clip(lo + gen.integers(0, _DAYS_PER_MONTH), 0, n_days - 1))
    return day, int(gen.integers(0, 86400))


# --------------------------------------------------------------------------- #
# Event buffer + assembly
# --------------------------------------------------------------------------- #
class _EventBuffer:
    def __init__(self):
        self.user: list[np.ndarray] = []
        self.spell: list[np.ndarray] = []
        self.etype: list[np.ndarray] = []
        self.frm: list[np.ndarray] = []
        self.to: list[np.ndarray] = []
        self.day: list[np.ndarray] = []
        self.sec: list[np.ndarray] = []

    def add(self, user, spell, etype, frm, to, day, sec):
        # np.array (not asarray) forces a copy: callers pass live state arrays
        # (e.g. spell_no) that mutate later — a reference here would corrupt
        # already-recorded events.
        k = len(user)
        self.user.append(np.array(user, dtype=np.int64))
        self.spell.append(np.array(spell, dtype=np.int64))
        self.etype.append(np.full(k, etype, dtype=object))
        self.frm.append(
            np.full(k, frm, dtype=np.int64) if np.isscalar(frm) else np.array(frm, dtype=np.int64)
        )
        self.to.append(
            np.full(k, to, dtype=np.int64) if np.isscalar(to) else np.array(to, dtype=np.int64)
        )
        self.day.append(np.array(day, dtype=np.int64))
        self.sec.append(np.array(sec, dtype=np.int64))

    def add_one(self, user, spell, etype, frm, to, day, sec):
        self.add(
            np.array([user]), np.array([spell]), etype, frm, to, np.array([day]), np.array([sec])
        )

    def frame(self, cal: Calendar) -> pd.DataFrame:
        if not self.user:
            return pd.DataFrame(
                columns=[
                    "user_id",
                    "spell_no",
                    "event_type",
                    "from_plan_id",
                    "to_plan_id",
                    "occurred_day",
                    "occurred_at",
                    "cancel_reason",
                ]
            )
        day = np.concatenate(self.day)
        sec = np.concatenate(self.sec)
        etype = np.concatenate(self.etype)
        # Why a ``cancel`` ended the subscription. Internal to this module:
        # it goes to subscriptions.cancel_reason, not to subscription_events.
        reason = np.full(len(etype), None, dtype=object)
        reason[etype == "cancel"] = REASON_VOLUNTARY
        reason[etype == _CANCEL_PAYMENT_FAILED] = REASON_PAYMENT_FAILED
        etype[etype == _CANCEL_PAYMENT_FAILED] = "cancel"
        return (
            pd.DataFrame(
                {
                    "user_id": np.concatenate(self.user),
                    "spell_no": np.concatenate(self.spell),
                    "event_type": etype,
                    "from_plan_id": np.concatenate(self.frm),
                    "to_plan_id": np.concatenate(self.to),
                    "occurred_day": day,
                    "occurred_at": timestamps_from_days(cal.start, day, sec),
                    "cancel_reason": reason,
                }
            )
            .sort_values("occurred_at", kind="stable")
            .reset_index(drop=True)
        )


def _finalize_events(events: pd.DataFrame, plan_index: PlanIndex) -> pd.DataFrame:
    if events.empty:
        return _empty_events()
    grp = events.groupby(["user_id", "spell_no"], sort=True).ngroup() + 1
    df = pd.DataFrame(
        {
            "event_id": np.arange(1, len(events) + 1, dtype=np.int64),
            "subscription_id": grp.to_numpy(),
            "user_id": events["user_id"].to_numpy(),
            "event_type": events["event_type"].to_numpy(),
            "from_plan_id": _nullable_plan(events["from_plan_id"]),
            "to_plan_id": _nullable_plan(events["to_plan_id"]),
            "occurred_at": events["occurred_at"].to_numpy(),
        }
    )
    # event_id ordered by occurrence time.
    df = df.sort_values("occurred_at", kind="stable").reset_index(drop=True)
    df["event_id"] = np.arange(1, len(df) + 1, dtype=np.int64)
    df["_loaded_at"] = pd.NaT
    return df


def _nullable_plan(series: pd.Series) -> pd.array:
    arr = series.to_numpy(dtype=np.int64)
    out = pd.array(arr, dtype="Int64")
    out[arr == 0] = pd.NA
    return out


def _derive_subscriptions(
    events: pd.DataFrame, plan_index: PlanIndex, cfg: ScenarioConfig, cal: Calendar
) -> pd.DataFrame:
    if events.empty:
        return _empty_subscriptions()
    e = events.copy()
    e["sub"] = e.groupby(["user_id", "spell_no"], sort=True).ngroup() + 1
    e = e.sort_values(["sub", "occurred_at"], kind="stable")

    activation = {"trial_convert", "direct_convert", "new", "resurrect"}
    closing = {"cancel", "trial_expire"}

    rows = []
    for sub, g in e.groupby("sub", sort=True):
        etypes = g["event_type"].to_numpy()
        occ = g["occurred_at"].to_numpy()

        trial_start_at = _first_time(g, "trial_start")
        started_at = _first_time(g, list(activation))
        # current plan = last positive to_plan transition
        pos = g[g["to_plan_id"] > 0]
        plan = int(pos["to_plan_id"].to_numpy()[-1]) if len(pos) else 0

        cancel_requested_at = _first_time(g, "cancel_request")
        last_type = etypes[-1]
        cancel_reason = None
        if last_type in closing:
            status = "canceled"
            canceled_at = occ[-1]
            cancel_reason = g["cancel_reason"].to_numpy()[-1]
        elif started_at is not None:
            status = "active"
            canceled_at = _NAT
        else:
            status = "trialing"
            canceled_at = _NAT

        user_id = int(g["user_id"].to_numpy()[0])
        trial_end_at = (
            trial_start_at + np.timedelta64(cfg.lifecycle.trial_days, "D")
            if trial_start_at is not None
            else _NAT
        )
        rows.append(
            (
                sub,
                user_id,
                plan if plan > 0 else pd.NA,
                status,
                trial_start_at if trial_start_at is not None else _NAT,
                trial_end_at,
                started_at if started_at is not None else _NAT,
                cancel_requested_at if cancel_requested_at is not None else _NAT,
                canceled_at,
                cancel_reason,
            )
        )

    df = pd.DataFrame(
        rows,
        columns=[
            "subscription_id",
            "user_id",
            "plan_id",
            "status",
            "trial_start_at",
            "trial_end_at",
            "started_at",
            "cancel_requested_at",
            "canceled_at",
            "cancel_reason",
        ],
    )
    df["plan_id"] = df["plan_id"].astype("Int64")
    df["cancel_reason"] = df["cancel_reason"].astype(object)
    for c in ("trial_start_at", "trial_end_at", "started_at", "cancel_requested_at", "canceled_at"):
        df[c] = pd.to_datetime(df[c])
    df["_loaded_at"] = pd.NaT
    return df


def _first_time(g: pd.DataFrame, etype) -> np.datetime64 | None:
    types = etype if isinstance(etype, list) else [etype]
    hit = g[g["event_type"].isin(types)]
    if hit.empty:
        return None
    return hit["occurred_at"].to_numpy()[0]


def _empty_subscriptions() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "subscription_id": pd.array([], dtype="int64"),
            "user_id": pd.array([], dtype="int64"),
            "plan_id": pd.array([], dtype="Int64"),
            "status": pd.array([], dtype="object"),
            "trial_start_at": pd.array([], dtype="datetime64[s]"),
            "trial_end_at": pd.array([], dtype="datetime64[s]"),
            "started_at": pd.array([], dtype="datetime64[s]"),
            "cancel_requested_at": pd.array([], dtype="datetime64[s]"),
            "canceled_at": pd.array([], dtype="datetime64[s]"),
            "cancel_reason": pd.array([], dtype="object"),
            "_loaded_at": pd.array([], dtype="datetime64[s]"),
        }
    )


def _empty_events() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "event_id": pd.array([], dtype="int64"),
            "subscription_id": pd.array([], dtype="int64"),
            "user_id": pd.array([], dtype="int64"),
            "event_type": pd.array([], dtype="object"),
            "from_plan_id": pd.array([], dtype="Int64"),
            "to_plan_id": pd.array([], dtype="Int64"),
            "occurred_at": pd.array([], dtype="datetime64[s]"),
            "_loaded_at": pd.array([], dtype="datetime64[s]"),
        }
    )
