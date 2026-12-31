# Canonical Breakdown trees

**Status:** 2026-11-20; Meridian's open pipeline rebuilt 2026-11-30. Eval-worlds spec §5 item 2. One tree per company in
`examples/breakdown_<company>_tree.yml`, the trees Breakdown's evaluation
scores against (Breakdown `knowledge/evaluation_spec.md` §4.3). This note says
what each tree is for, why it has its shape, which scenarios the world sets
now plant, and what is still missing.

## Rules every tree follows

- **Every fetched node binds to a generator metric by name**: the last part
  of its `source`. A world set serves the tree with no bindings file, and
  `scripts/verify_consumers.py` checks each `source` against `mf query`.
- **Formula where an identity exists, learned where the relation is
  behaviour.** Revenue = volume × price per unit, bookings = wins × deal size,
  net = gross − deductions are formulas; one funnel stage into the next, ad
  spend into traffic, sell-through into reorders are learned edges.
- **Fan-in stays small.** No formula has more than three parents
  (Breakdown's Shapley cap is ten); no learned node has more than two.
- **Price and mix are answered by slicing a rate, not by per-member nodes.**
  Breakdown splits a sliced rate's change into `within` (the member's own
  rate moved) and `mix` (weight moved between members). A mix shift moves no
  member total in the direction a per-member tree would need (tees units
  down 25%, every other category up, total exactly unchanged), so a node per
  category would show offsetting gaps and no cause; the rate's `mix` term is
  the answer. Every tree therefore carries a price-per-unit rate with the
  dimension the mix lives in.
- **Each tree has a rate, a stock, a learned edge, a formula and a sliceable
  dimension** (spec §5 item 2).
- `breakdown check` passes on all four (run from the breakdown repo with the
  `dbt` extra's `mf` on `PATH`; the trees use the `local` provider, because
  the `dbt` provider refuses cumulative metrics such as `customer_base`).
  The provider's `project_path` is relative, so run it from `examples/`,
  with each dbt project parsed (`dbt parse` writes the
  `target/semantic_manifest.json` the stock check reads).

## Alpenglow (retail_dtc)

**Questions.** Why did net revenue drop: traffic, conversion, basket, price,
discounts or returns? Which channel, device, country? Revenue up with units
flat: price or mix? Is the margin decline price or mix? Which category's
returns?

**Shape** (18 nodes; daily funnel, weekly returns and apex):
`marketing_spend → sessions`; `converting_sessions = sessions ×
conversion_rate`; `customer_base → returning_customer_orders`; `orders =
converting + returning`; `orders → units`; `gross_revenue = units ×
avg_unit_price`; `discounted_orders → discounts`; `returned_units = units ×
return_rate`, `→ refunds`; `net_revenue = gross − discounts − refunds`;
`gross_margin = gross_revenue × margin_rate`.

**Why.** It keeps the spine of Breakdown's benchmark tree (which grew the old
nine-flow chain into rates, a stock and identities) with two changes. Every
node binds by name, so the four channel-session nodes that needed a bindings
file became one `sessions` node sliced by channel. And revenue is
units × price per unit, not orders × AOV, because the category mix lives in
order lines: a category-demand shift moves neither orders nor total units.

**The tees fix.** `tees_demand_slump` was rooted at `units[category=tees]`
and the tree had only total `units`, which it moves by exactly zero: the root
landed on a node the anomaly never moved. Two changes:

1. The generator gained `item_revenue` and `avg_unit_price` (item revenue /
   units) on the order-line model, sliceable by category, and the tree
   carries `avg_unit_price` with a `category` dimension.
2. Ground truth gained `root_metric_mix`: for a mix-shift driver, the ratio
   whose total it moves (`category_demand.* → avg_unit_price`), next to the
   unchanged root slice. It is the mix analogue of `root_metric_rate`.

Measured on the three-seed set (`out/worlds/canon_alpenglow_retail_dtc`):
`avg_unit_price` total +4.6% (established at 10%), while every category's
own price per unit moves by under 0.5% (none established) and units move
−25.5% at tees and +6 to +9% in every other category, total exactly zero.
So the whole change in `avg_unit_price` is `mix`, located at tees, and the
root now has a node the anomaly moves. The list-price scenario added beside
it is the contrast: `pants_price_increase` moves avg_unit_price[pants] by
+12.0% (`within`) and pants units −13.9% (`mix`).

Verified with Breakdown's runner loader (read-only, from its worktree): all
18 nodes are served from the series file with no bindings. The runner does
not read `root_metric_mix` yet, so today it still maps the tees root to
`units`; it needs the same rule it has for `root_metric_rate` (below).

## Meridian (b2b_services)

**Questions.** Why did bookings drop: fewer wins or smaller deals? Fewer
wins because the top dried up or a stage stopped converting, which stage,
industry, source? Is the cycle stretching; are deals stalling (open pipeline
up) or not arriving (down)? Bookings held but invoicing fell: is delivery
slipping? Is cash keeping up?

**Shape** (17 declared nodes plus the derived exit rate, weekly): `leads →
qualified_deals → proposals_sent → negotiations → deals_won` (learned, lags
0/1/2/1 weeks, priors at the configured advance rates); `bookings =
deals_won × avg_deal_size`; `leads → deals_lost`; `closed_deals = won +
lost`; `win_rate = won / closed`; `open_deals` accumulates `leads` and
drains at `deal_exit_rate` (Form R, derived from `closed_deals`, below);
`open_pipeline_value = open_deals × avg_open_deal_value` (below);
`bookings → invoiced_revenue →(4 weeks) collected_cash`; and two diagnostics with no edges,
`sales_cycle_days` and `pipeline_age_days`.

**Why.** Weekly, because a few deals close a day, none at weekends, each a
lognormal amount. The funnel is learned with a lag per stage because stage
entries are dated by event and a stage takes days to weeks; the coefficients
are the stage conversion rates. Win rate is a close-date ratio (a lead
drought briefly raises it), so it is a sink to read beside the funnel. The
open pipeline answers "stall or drought", and since 2026-11-30 it says
which by its identity (below). Its value is an identity too, since
2026-12-02: the count of open deals times their mean value
(`avg_open_deal_value = open_pipeline_value / open_deals`, both week-end
levels, so a week's mean is the last day's value over the last day's count).
It was a learned edge from `open_deals` with a coefficient prior near the
mean deal value and a trend for the rest. As a product, a price change
lands on `avg_open_deal_value` with the count unmoved (`discounting_creep`
−15.7%, `rate_card_increase` +11.0%, open deals exactly 0), and a stall
or a demand change lands on `open_deals` with the mean flat
(`legal_backlog` −0.3%, `outbound_team_turnover` +2.8% ± 3.1 over ten
seeds). The identity closes to floating precision at week grain
(largest relative residual 2.6e-16 over four seed-0 worlds, loaded through
Breakdown's `local` provider), and the tree keeps the node's
`source`, so Breakdown checks it against the fetched value at load.
Invoicing has one lag per parent,
so the edge carries the 40% invoiced at signing and the delivery balance sits
in the level: a delivery slowdown shows as an innovation at
`invoiced_revenue` with bookings unmoved.

**The cycle edges (2026-11-24).** The tree used to have `sales_cycle_days →
deals_won` and `sales_cycle_days → open_deals`. Two things were wrong with
that. `sales_cycle_days` is a mean over the deals *won* that week, so it is
an outcome measured on the wins, not a cause of them or of the open
pipeline: in `legal_backlog` it moves only once the delayed deals close
(onset about three weeks in, +15% over the window), after wins have already
dipped. And it has no value in a week with no win; the pipeline starts
empty, so a world's first three weeks are such weeks, and Breakdown refuses
to fit over an undefined period, which refused every fit of `open_deals`
and `deals_won` whose history reached back to them.

Now:

- `sales_cycle_days` stays, because it is the number a sales team reports,
  but as a diagnostic with no children. A source node is never fitted, so
  its undefined weeks cost nothing beyond its own window values.
- `pipeline_age_days` (new: `open_deal_age_days / open_deals`, the mean days
  since creation of the deals open at the week's end, both week-end levels)
  is the cycle time measured on the pipeline. It has a value every week.
  It fed `open_deals` beside `leads`, the Little's-law reading
  (open = arrivals × time open), until the identity below replaced the
  edge on 2026-11-30. Fitted on the demo world through
  2025-05-04: `leads` 0.75 [0.54, 0.97] open deals per weekly lead,
  `pipeline_age_days` 15.5 [7.5, 22.9] open deals per day of age, both
  positive as declared, no divergences.
- `deals_won` has only `negotiations`. A slowdown delays every stage exit,
  so it reaches wins through the stage counts; after a backlog clears, wins
  rebound above negotiations while the pipeline is still old, so no cycle
  measure has a single sign against wins.
- `cycle_time_scale` (`legal_backlog`) then rooted at `pipeline_age_days`
  (+9.9% over the declared window, onset about five days in, established on
  three seeds), not `sales_cycle_days`, which has no descendant now and so
  could not be scored. Since schema 3 its truth names two acceptable roots,
  `[pipeline_age_days, open_deals]` (spec §10.11). Since 2026-11-30 it is
  `[deal_exit_rate, open_deals, pipeline_age_days]` (below).
- `avg_deal_size` is unchanged: it is the same kind of rate (over wins,
  undefined in the same weeks), but it is a factor of the bookings identity,
  not a learned parent, so it is never fitted. Over a window holding one of
  those weeks the bookings decomposition is refused, which is correct.

What the age edge did not do (the reason it is gone): the age *trails* a stall. In the first week
or two of `legal_backlog` the deals held back are young ones at the lead
stage, so the age dips (−5%) while open deals rise (+11%), and it peaks
after the window ends. An RCA of `open_pipeline_value` over the declared
window on the demo world ranks `open_deals` itself first (0.94),
`pipeline_age_days` second (0.12): most of the pile-up is the open
pipeline's own innovation. That is the honest reading of a stock-flow tree
(the open pipeline rose with arrivals flat), and the age confirms it is
time, but a scorer that wants the root ranked first will mark the story
missed at the declared window. The stock and its age also share a
population, so the edge is an accounting model, not an independent cause.

**The age, week by week (2026-11-30).** Relative to the null twin, three
seeds (0/1/2), week 0 = 2025-05-05..11, the stall is weeks 0–5:

| Week | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `pipeline_age_days` % | −5.0/−4.7/−5.5 | −1.9/+0.3/−3.7 | +3/+4/+1 | +9/+13/+9 | +19/+16/+21 | +27/+27/+32 | +31/+45/+43 | +41/+54/+48 | +41/+45/+40 | +44/+43/+36 | +34/+36/+28 | +26/+29/+24 |
| `open_deals` % | +11/+11/+10 | +25/+22/+20 | +37/+33/+29 | +35/+47/+34 | +52/+52/+58 | +50/+52/+61 | +44/+55/+52 | +34/+36/+36 | +27/+25/+26 | +20/+20/+17 | +12/+14/+11 | +8/+8/+8 |
| exit rate % | −17/−18/−20 | −32/−27/−26 | −35/−33/−34 | −25/−39/−31 | −45/−37/−46 | −34/−36/−40 | −25/−33/−24 | −19/−19/−20 | −15/−12/−13 | −14/−13/−8 | −5/−8/−6 | −4/−5/−5 |

The dip in the age is in every seed. The +9.9% of `f389943` is the mean of
the daily values over the window; Σ age / Σ open deals over its six week ends
(Breakdown's window value for this rate) is +10.4%, and the window's last
day is +28% (`rel_change_aggregated`). They average different stretches of a
path that starts negative, so they agree.

**The stock identity closes exactly.** Every deal enters as a lead and
leaves by a close, so

    open_deals[t] − open_deals[t−1] = leads[t] − closed_deals[t]
    closed_deals = deals_won + deals_lost

with zero residual on every day and every week (W-SUN, open deals at the
week's last day, flows summed) of the three-seed null worlds and of every
rate-anomaly single, `legal_backlog` included; on the demo world's
MetricFlow week grain it closes in 95 of 105 weeks.
`tests/b2b_services/test_stock_identity.py` holds it. The inflow is `leads`
(deals created, by creation date, from `fct_deals`) and the exits are
`closed_deals` (closed-won and closed-lost stage events, by event date,
from `fct_stage_events`), both already flow metrics; no new metric is
needed. The data-quality anomalies break it, which is their signature:
`deals_closed_at_nulls` (a deal with no close date stays open, residual up
to +61 a week for about ten weeks) and `stage_events_sync_gap` (the closes
vanish for a week, residual +163 to +194); those are the ten demo weeks.
Since 2026-12-29 `fct_deals` takes a missing close date from the deal's
closing stage event, so `deals_closed_at_nulls` no longer leaves deals open
or drops won deals, and the identity closes under it. The numbers in this
document for that fault were measured before the change.
`stage_events_sync_gap` still breaks the identity.

The realized **exit rate**, `closed_deals[t] / open_deals[t−1]` (the hazard
of an exit-rate identity, S[t] = S[t−1]·(1 − h[t]) + leads[t]), is about
0.6 a week in a null world and is where `legal_backlog` shows first: −17%
to −20% in week 0, −25% to −46% through the stall, back within 5% by week
11, in every seed (table above). It is the root of this story since the tree
declares the identity on `open_deals` (next).

**The open pipeline as an identity (2026-11-30).** Breakdown's S26 lets a
stock declare that it changes only through its flows (`accumulates:`), and
the tree now does.

Before:

```yaml
- name: open_deals
  kind: stock
  parents: [leads, pipeline_age_days]
  expected_signs: { leads: positive, pipeline_age_days: positive }
  trend: { type: linear, sigma: 0.2 }
```

After:

```yaml
- name: open_deals
  kind: stock
  accumulates:
    inflows: [leads]
    exit_rate: deal_exit_rate      # derived by the engine, not bound
    outflows: [closed_deals]       # what the exit rate is derived from
```

`pipeline_age_days` stays as a source node with no children. It describes
the same deals as the stock, so it is a diagnostic of `open_deals`, not a
cause of it; the tree's comment says it should be declared
`diagnostic_of: open_deals` once Breakdown has that field.

*Why Form R, not Form F.* Form F (`inflows: [leads]`, `outflows:
[closed_deals]`) would also close exactly, but it spreads a stall over
the closes path, and closes are the wrong answer to "why is the pipeline
up": under `legal_backlog` they fall less than the exit rate (−14% to −17%
over the window, against −31% to −33%), because more deals are open to
close. Form F also credits closes that merely reacted to a lead surge (more
open deals, more closes) with the opposite sign. Form R says what a RevOps
analyst means by a stall, deals leaving more slowly, in one row: the share
of the open pipeline that closes each week. It is a one-compartment model of
a four-stage pipeline, so the exit rate is a mixture: after a stall clears,
the pipeline holds more slow deals and the aggregate rate stays a few
percent low for weeks (weeks 7 to 11 of the table above) with no deal's
hazard still raised. Slicing it by stage is the follow-up, not modelled
here.

*Why with `outflows`.* The closes are measured, so the exit rate is
derived from them and the identity keeps a residual; implied, the residual
would be folded into the exit rate. That residual is the data-quality
signal: the identity closes exactly in every clean and every rate-anomaly
world, and breaks only under `deals_closed_at_nulls` and
`stage_events_sync_gap` (below; since 2026-12-29 only under the sync gap,
because the dbt project repairs a missing close date from the stage event).

*What the identity buys.* The old regression asked a level-on-level edge to
describe an integral: its trend absorbed the carry-over, the stall's onset
was left in the local level, and an RCA ranked `open_deals`' own innovation
first. Now RCA replays the stock exactly from its opening level, splits the
gap into momentum (what it would have done anyway) and per-path Shapley
shares for `leads` and `deal_exit_rate`, and measures the remainder; the
exit rate is a root node, ranked above the stock it drains; and what-if on
the exit rate reads Little's law (`open* = leads / h`) with the time the
pipeline takes to get there.

*The truth.* `cycle_time_scale` roots at `[deal_exit_rate, open_deals,
pipeline_age_days]`. The generator measures `deal_exit_rate` itself
(`closed_deals / deal_days_at_risk`, the deals open at the start of each
day from `fct_deal_days`, summed): at day grain it is exactly the engine's
`closed_deals[t] / open_deals[t−1]`; over a week or a window it is exits
per open deal-day. The engine's weekly value is about 0.6 and the
generator's weekly MetricFlow value about 0.08 (per day), so read the two
by relative change, never by level. Over the declared window those agree:

| Seed | engine-style Σ closes / Σ week-start open | generator, Σ closes / Σ deal-days |
|---|---|---|
| 0 | −32.1% | −31.6% |
| 1 | −32.6% | −32.0% |
| 2 | −33.9% | −34.1% |

The truth's name is the tree's `exit_rate` name on purpose. Breakdown's
eval runner maps a root metric that no node is bound to onto a derived
node of the same name, so the tree must **not** bind `deal_exit_rate` as a
source: a declared metric of that name would collide with the engine's
derived node, and the parser refuses it. A tree that names its exit rate
differently would need the runner to read `exit_rate_of` instead of the
name; nothing does that today.

**RCA on the rebuilt tree (2026-11-30).** These runs predate the value
identity: `open_pipeline_value` was still learned from `open_deals`, so
`avg_open_deal_value` is not in the ranking. The decomposition of
`open_deals` into its paths does not depend on its child. Breakdown `feat/s26-accumulation`,
`local` provider over each single world of `out/worlds/canon_meridian`
(dbt built), target `open_pipeline_value`, the declared window, reference
defaulted (the 24 weeks before it), NUTS. `pipeline_age_days` is not an
ancestor of the target now, so it is not ranked; that is the point of
making it a diagnostic.

| Seed | 1st | 2nd | 3rd | exit-rate path (share of `open_deals` gap, 95% CI) | `leads` path | momentum | unexplained |
|---|---|---|---|---|---|---|---|
| 0 | `deal_exit_rate` 0.67 | `leads` 0.15 | `open_deals` 0.014 | +168 of +208 (81%), [164, 173] | +36 (17%) | +3.5 | 0 |
| 1 | `deal_exit_rate` 0.75 | `leads` 0.21 | `open_deals` 0.014 | +188 of +242 (77%), [182, 194] | +51 (21%) | +3.4 | 0 |
| 2 | `deal_exit_rate` 0.54 | `leads` 0.12 | `open_deals` 0.003 | +253 of +310 (81%), [246, 260] | +56 (18%) | +1.4 | 0 |

The exit rate is −29% / −32% / −39% against the reference. The `leads`
share is not the anomaly: leads grow about 6% between a reference that
starts in November and the window, which the defaulted reference counts.
With a matched six-week reference (2025-03-24 to 2025-05-04, seed 0) the
exit rate takes 101% of the gap (+173, CI [170, 175]), `leads` −2%, and the
ranking is `deal_exit_rate` 0.80, then `leads` 0.013. The UI's reference
sensitivity note says the same: one block earlier, `leads` would lead.

Under a demand-side anomaly the exit rate stays quiet. `outbound_team_turnover`
(seed 0, its window, target `open_pipeline_value`): `leads` ranks first;
inside `open_deals` (−48 a week, −11%) the inflow path is −46 (97%) and the
exit rate +0.6 (−1%), with the exit rate itself +1.3%.

A broken identity shows as the stock's own residual. `stage_events_sync_gap`
(closes vanish from stage events for a week; the deals still leave the
pipeline): the derived exit rate falls 59%, so its path claims +200 of a
+36 gap, and `unexplained` is −194, exactly the week's missing closes;
`open_deals` ranks first (0.43) on that residual, the exit rate second
(0.09). `deals_closed_at_nulls` (closes with no close date stay open):
`unexplained` +37 of a +48 gap, `open_deals` first (0.59). Averaged over
the whole loaded window neither fault reaches Breakdown's 1% drift bar
(0.30% and 0.19% of gross flow), but its per-period break check (S26,
`IDENTITY_BREAK`: any single period above 5% of the mean gross flow) names
both faults' weeks at load: the sync gap one week at 31%, the null
`closed_at` two weeks at 6.2% and 5.9%. (Measured before 2026-12-29. The
dbt project now takes a null `closed_at` from the closing stage event, so
`deals_closed_at_nulls` moves no metric and has no weeks to name. It is
still visible in the raw table, as a null rate on `crm.deals.closed_at`.)

## Bristlecone (cpg_wholesale)

**Questions.** Net sales down: volume or price per case; price within a
category or mix? Shipments down because shoppers bought less, or because a
retailer destocked? Which retailer or category lost consumption? Promotion or
advertising?

**Shape** (9 nodes, weekly): `trade_spend, marketing_spend → pos_units →
pos_dollars`; `pos_units →(1 week) shipped_cases`; `shipped_cases, pos_units
→ trade_inventory_build` (stock); `wholesale_net_revenue = shipped_cases ×
avg_case_price`; `wholesale_gross_revenue = net + trade_spend`.

**Why.** Weekly because POS is. Shipments replenish last week's scans, so
one week's lag is the mechanism. The inventory build is the sell-in less
sell-through stock; it sits under both flows with a loose local level
carrying last week's balance. Advertising is an edge into POS because that is
what an analyst believes; in this company it is decoupled by construction, so
the right answer is that it explains nothing. Retailers: POS slices by
`retailer_banner`, shipments by `channel_type`, which here name the same
five retailers.

## White Cube (b2c_saas)

Adopted from Breakdown's `demo/white_cube_tree.yml` (the header and provider
differ, and since 2026-12-29 the churn branch, below). It is the tree the runner already scores
against, it has been reviewed more than any other, and the old example here
(MRR = ARPU × active subscriptions as apex, new MRR learned from counts) was
weaker on every count. Its config cannot gain anomalies without moving the
pinned golden hashes, so its scenario gaps below stay gaps.

**Churn branch (2026-12-29).** The semantic layer now has two churn rates.
`customer_churn_rate` is renewal-based: subscriptions up for renewal in the
period that had cancelled, over all those up for renewal, with a cancel
counted on the renewal date it prevented. `daily_churn_rate` is cancels over
subscription-days, counted on the day of the cancel. The tree's rate node
was `customer_churn_rate` when that name meant the week's cancels over
active subscriptions, with `churned_subscriptions = active_subscriptions ×
customer_churn_rate`. Under the new meaning that product is not the week's
cancellations, so the copy here uses the per-day rate:
`churned_subscriptions = subscription_day_count × daily_churn_rate`, exact at
any grain, with a new `subscription_day_count` node (member-days) whose
parent is `active_subscriptions`. The coefficient prior on
`member_activity_rate → daily_churn_rate` is the old weekly one divided by
seven. This edit has not been run through Breakdown, and Breakdown's demo
tree must change in step before White Cube scores are compared again. The
ground-truth `root_metric_rate` of a `churn.<plan>` anomaly is now
`daily_churn_rate`.

**Cancel at period end (2026-12-30).** A cancel request now ends the
subscription on its next renewal date, so `churned_subscriptions` and
`daily_churn_rate` are dated on renewal dates and lag the request by up to a
month (monthly plans) or a year (annual plans). The tree is unchanged, and
its identities still hold: `churned_subscriptions = subscription_day_count ×
daily_churn_rate` and `churned_mrr = churned_subscriptions × churn_arpu` are
exact. What no longer holds as written is the learned edge
`member_activity_rate → daily_churn_rate`, which assumes the low-engagement
week is the week the subscription ends. Engagement moves the request hazard,
so the contemporaneous edge is now `member_activity_rate →
daily_cancellation_request_rate` (requests over subscription-days, with
`cancellation_requests` as its count), and churn follows it with the lag
above. Proposed, not made: move the edge to the request rate and learn
`churned_subscriptions` from lagged requests. It needs a run through
Breakdown first. The ground-truth root of a `churn.<plan>` anomaly is now
`cancellation_requests`, and its `root_metric_rate` is
`daily_cancellation_request_rate`; the tree has neither node, so a runner
that matches on the root will not find it until the tree gains them.

Proposed, not made: carry `mrr` as a stock beside `active_subscriptions`
(today the tree explains flows only, so an analyst asking "why is MRR lower
than last quarter" must sum `net_new_mrr`); and a price node for plans,
which needs a generator driver White Cube does not have.

## Scenario coverage

Each cell names the anomaly. **New** ones were added with this note; the
drivers marked † were added to the generator for them (each exactly 1.0
unless an anomaly moves it, drawing nothing, so every existing raw table is
byte-identical and they stay out of the surprise pool).

| Scenario | Alpenglow | Meridian | Bristlecone | White Cube |
|---|---|---|---|---|
| Pricing change | **pants_price_increase** (price.pants† +12%, permanent) | discounting_creep; **rate_card_increase** (+12%, permanent) | **teas_list_price_increase** (price.teas† +8%, permanent) | none (no price driver) |
| Mix shift | tees_demand_slump | none possible (gap) | tinctures_viral_spike, teas_demand_scare (category mix in avg_case_price) | none |
| Channel / retailer loss | **paid_search_account_suspended** (spend ×0.05, 2 weeks) | **referral_partner_exit** (referral leads ×0.3, permanent) | whole_earth_delisting; **summit_mart_capsules_delisting** (one banner, one category, permanent) | none |
| Sell-in vs sell-through | | | **summit_mart_destock** (ordering.mass† ×0.6) | |
| Bookings vs invoicing | | **delivery_capacity_crunch** (delivery_time_scale† ×1.6) | | |
| Seasonal miss | **holiday_organic_shortfall** (organic ×0.75, Nov–Dec) | **spring_inbound_miss** (website leads ×0.7) | **mild_flu_season** (teas ×0.8, Dec–Feb) | none |
| Data-quality break that moves metrics | **order_items_partial_load**; orders_session_id_nulls | **stage_events_sync_gap** (deals_closed_at_nulls moved the open pipeline until 2026-12-29; dbt now repairs it) | pos_feed_outage | product_pipeline_outage |
| Off-tree cause | none (see gaps) | none | none | none |
| Slow drift vs step | **organic_conversion_erosion** (ramp to 0.8) | **proposal_conversion_erosion** (ramp to 0.8) | **greenfields_shelf_erosion** (ramp to 0.75) | latam_campaign_spend_ramp |
| Two simultaneous causes | **paid_search_account_suspended + email_checkout_link_bug** (different nodes, same fortnight) | **rate_card_increase + rate_card_pushback** | **summit_mart_destock + tinctures_competitor_launch** | none |
| Decoy (edge that should explain nothing) | | | brand_budget_cut | |

**Sizes**, cross-seed mean relative change over the declared window on the
three-seed sets (`out/worlds/canon_*`, seeds 0–2, null plus every single),
root / top of tree. Top-of-tree weekly noise from spec §9.4: Alpenglow net
revenue 7.3%, Meridian bookings 48%, Bristlecone net sales 7.6%.

| Anomaly | Root | Top |
|---|---|---|
| teas_list_price_increase | avg_case_price[teas] +8.0% | net sales −0.9% (price and volume offset: the point) |
| summit_mart_destock | shipped_cases[mass] −38% | −8.4%; POS exactly unchanged |
| tinctures_competitor_launch | pos_units[tinctures] −25% | −4.3% |
| mild_flu_season | pos_units[teas] −20% | −11.6% |
| summit_mart_capsules_delisting | pos_units[capsules, summit_mart] −98% (total −2.8%) | −2.6% (permanent) |
| greenfields_shelf_erosion | pos_units[greenfields] −11.6% | −2.8% over the ramp (it then holds at 0.75) |
| spring_inbound_miss | leads[website] −30% | bookings −8.9% (open: B2B bookings noise) |
| proposal_conversion_erosion | proposals_sent −8.7% | bookings −4.7% |
| delivery_capacity_crunch | invoiced_revenue −7.0% | bookings exactly unchanged |
| rate_card_increase | avg_deal_size +9.3% | bookings +9.3% |
| rate_card_pushback | deals_won −16.7% | bookings −15.3% |
| referral_partner_exit | leads[referral] −71% | bookings −7.2% (open) |
| pants_price_increase | avg_unit_price[pants] +12.0% (own price; pants units −13.9%, others +2%, total exactly 0) | net revenue +1.1% |
| paid_search_account_suspended | marketing_spend[paid_search] −95% | −7.2% |
| email_checkout_link_bug | conversion_rate[email] −48% | −4.1% |
| holiday_organic_shortfall | sessions[organic] −25% | −3.5% |
| organic_conversion_erosion | conversion_rate[organic] −9.5% over the ramp | −1.0% over the ramp |
| order_items_partial_load (dq) | moves units, item_revenue, avg_unit_price, gross_margin; not gross_revenue | 0 |

What these sizes mean for the §9.4 problem (most stories too small to see
from the top): the new Bristlecone stories are all at or above its weekly
noise except the delisting and the erosion, which are permanent and so
show over longer windows.
Meridian's bookings are so noisy weekly (48%) that only the cycle backlog
and the pushback clear it; that is the business, not the magnitudes, and
the B2B tree is meant to be read at the funnel stage. The price changes are
deliberately small at the top: a price change that volume offsets is the
case a price-volume tree exists to catch.

## What Breakdown's runner must change to use these trees

- **Tree paths.** `--tree <fake_companies>/examples/breakdown_<company>_tree.yml`.
  No `--bindings` file: every node binds by name. The runner's
  `bindings/alpenglow_tree.yml` belongs to its own benchmark tree, not this
  one. The canonical White Cube tree is the runner's demo tree with another
  provider block, so its scores carry over (the tree hash differs).
- **Read `root_metrics`** (schema 3, spec §10.11): an anomaly may have
  several acceptable roots, primary first; a tree that names any of them at
  the root slice has found it. Meridian's `legal_backlog` is the first.
  Its primary, `deal_exit_rate`, is not a bound node but the node the
  engine derives for `open_deals`; the runner's `_bound` already maps a
  root metric that no node serves onto a node of the same name.
- **Read `root_metric_mix`** the way it reads `root_metric_rate`: when the
  ratio it names is a non-formula node, the truth is that node
  (`on_tree_mix`). Checked against the runner's own `map_root` with the
  field substituted: the tees slump maps to `avg_unit_price`. Without it the
  runner maps the root to `units`, which the slump moves by exactly zero.
- **Score localization inside a node by slice.** These trees localize price
  versus mix, a retailer, a stage's industry by a node's `dimensions`; the
  runner swaps the provider for `mock`, whose slices are synthetic, so
  nothing below a node is scored today. It needs a slice fetcher over the
  series file (every metric is already exported by every dimension the trees
  declare) and a slice score against `root_slice`.
- **Week values of the stocks** are now MetricFlow's own: the snapshot
  measures are semi-additive and the cumulative stocks declare
  `period_agg: last` (spec §10.10), so `open_deals`, `open_pipeline_value`,
  `trade_inventory_build` and `mrr` come back as their week-end level from
  `mf query` and from the runner's loader alike. Breakdown's C66 stock
  refusal passes on all four trees (`trade_inventory_build` is a warning:
  C66 does not model a cumulative metric's fold, so it cannot verify it).
- **Two causes at once** need a world holding exactly both (spec §10.8 case
  2); until the generator builds one, score the pair on each single world and
  on `--story`.
- **Delivery crunch** onset is about two months after its declared window
  (see the gaps below); the runner's onset rule (first difference, then
  `onset`) should pick it up, but the declared-window effect understates it.

## Known gaps

**Generator metrics a realistic tree wants and the generator lacks:**

- CPG: **distribution** (stores selling, ACV-weighted distribution, points
  of distribution) and **velocity** (units per store per week). Store counts
  are config constants with no table, so "is it distribution or velocity" (the
  first CPG question after "price or volume") cannot be asked; a delisting is
  modelled as velocity or demand, not as fewer doors.
- CPG: **retailer on shipments.** `shipped_cases` slices by `channel_type`,
  not `retailer_banner`; they coincide in this config (one banner per
  channel), and would not with two grocers.
- CPG: **trade spend is ~0.3% of gross**, against 15–25% in real CPG, and it
  exists only during five promotions; base list price per case
  (gross / cases) is not a metric, so the gross-to-net bridge has no rate.
- CPG: **promotion and holiday calendars** are not data (spec §5 item 1); a
  tree cannot declare them as known events except by hard-coding dates.
- B2B: **backlog and utilization.** Contracted-but-undelivered value (a
  stock), delivery capacity and billable hours do not exist; the delivery
  crunch is visible only as late invoices.
- B2B: **stage conversion rates** as metrics (cohort-dated: of deals entering
  a stage in week w, the share that advanced). The tree learns them as edge
  coefficients instead, which is weaker for a rate that changes.
- B2B: **no mix driver.** Lead source and size tier do not change win rate
  or cycle in the generator, so a shift toward small accounts moves deal size
  only through `deal_size`; no mix-shift scenario is possible.
- Retail: price elasticity only **reweights the basket** (lines per order do
  not read price), so a price rise never loses total units; and
  category demand is pure mix, so a warm winter cannot cut total jacket-led
  demand.
- Retail: a `paid_sessions` metric (sessions from paid channels). The spend
  edge regresses all sessions on spend; only the paid share responds.
- All: **cost of goods / COGS changes** (unit costs are fixed), so "is the
  margin decline cost" has no scenario.

**Scenario gaps:**

- **Off-tree causes: none planted.** Root labels name the metric closest to
  the driver, and every driver's closest metric is a node of its canonical
  tree, so no anomaly is off-tree by construction. Off-tree is a property of
  a (tree, anomaly) pair; the honest way to test it is to run the canonical
  tree with the root's node removed (Breakdown's runner already reports
  `off_tree` when the root is not a node). Planting one would mean leaving a
  realistic node out of a canonical tree.
- **Two simultaneous causes are planted, but no world holds exactly both.**
  `worlds --singles` builds one world per anomaly; `--story` builds every
  anomaly at once. A world with exactly the pair needs the `--combos A+B`
  option of spec §10.8 case 2, not built. `generate --anomalies
  only:A,B` builds one by hand today.
- **White Cube** gets nothing new: any change to its config moves the pinned
  B2C golden hashes. Missing there: a plan price change, a mix shift between
  plans, a channel loss, a seasonal miss, two causes at once.
- **The delivery crunch's effect lands after its declared window**: the
  window dates the signings, and their balance invoices fall due about two
  months later. Measured over the declared window it is −7% (established at
  10% on three seeds, not at 1%); score it over the window shifted by the
  delivery time, by the recipe in spec §10.7.

---

*This document is written and maintained by an AI agent (Claude), with human oversight.*
