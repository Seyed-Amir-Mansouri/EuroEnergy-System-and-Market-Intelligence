# G02 v2 decision · 18 December 2026

**Keep the 47-area joint model. Advance no new candidate.** The best eligible
change combined Norwegian reservoir bids with a lower-priced segment for
historically persistent output. Price MAE fell from €71.56 to €66.41/MWh on
the five known weeks. The 7.20% reduction missed the proposed 15% threshold.
Using the unrounded control, the cutoff was €60.8241/MWh.

**Delivery.** The [registered study](../data/validation/formation-development-v2.json)
ran both controls and all nine available configurations across six weeks,
including the separate March diagnostic. The [input audit](price-formation-v2.md)
and [source decisions](price-formation-v2-sources.md) exclude four conditional
cases. No original quarter-hour replacements were verified for the production
and load gaps. The two coal cases lacked daily assessments. None of those
four cases was scored. The other cases used unchanged demand and production
inputs. The 44,352 quarter-hour solves and checks took 237.77 seconds in
the recorded run, with no purchases.

**Performance.** Neither eligible change met every screen. The combined
reservoir and low-bid case beat both controls on price and spread MAE.
Native generation error fell 2.43% and exchange error rose 0.19%, within
the 2% limits. It missed only the aggregate price reduction requirement.
The low segment alone missed the price and spread requirements.

**Qualification.** Withheld. The existing `water_median` nomination,
production defaults and pilot release conditions are unchanged. No region
qualifies. The observed weeks lack winter coverage and have already informed
development. No independent confidence interval or day-ahead forecast score
can be inferred. The DE-LU forecast holdout and all reserved outcomes stayed
sealed. Independent qualification remains separate under V02.

## Five-week comparison

The [machine-readable scorecard](benchmarks/formation-evidence-v2.json)
contains the registered contrasts, all 38 zone errors, 17 signed spread
errors, seasonal and weekly warnings, dispatch coverage, energy balances,
capture prices and timing. Price and spread errors and bias are in €/MWh.
Bias is simulated minus observed. Generation and exchange errors are in MW
at native measurement cadence. Each week has equal weight.

| Case | Price MAE | Bias | Spread MAE | Generation MAE | Exchange MAE | Solve seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| National control | 73.29 | −36.01 | 19.07 | 492.37 | 1,137.20 | 10.16 |
| Joint control | 71.56 | −38.66 | 19.52 | 496.47 | 1,138.80 | 12.03 |
| Original reservoir reference | 67.30 | −39.70 | 17.07 | 496.52 | 1,166.11 | 11.72 |
| Low segment | 70.59 | −39.94 | 19.60 | 484.24 | 1,122.25 | 12.13 |
| **Reservoir and low segment** | **66.41** | **−41.01** | **17.10** | **484.39** | **1,140.95** | **12.10** |
| Gas without allowance cost | 62.16 | −28.86 | 19.91 | 533.85 | 1,150.11 | 11.64 |
| Gas at 56% efficiency | 54.53 | −20.41 | 20.39 | 556.73 | 1,159.02 | 12.09 |
| Gas at 48% efficiency | 50.66 | −14.53 | 20.69 | 561.30 | 1,156.54 | 11.86 |
| Thermal peak without margin | 75.37 | −33.69 | 19.85 | 480.54 | 1,134.37 | 12.53 |
| Wider westbound limit | 71.63 | −38.40 | 19.44 | 497.05 | 1,140.88 | 11.91 |
| Reservoir and wider westbound limit | 67.31 | −39.32 | 16.89 | 496.76 | 1,164.04 | 11.62 |

Only the two low-segment cases were eligible for selection. All thermal
and transfer changes are diagnostic. The full sample includes 127,680
price and 57,120 spread observations, 90,720 free exchanges and 485,432 of
493,080 expected non-proxy generation observations. There were 6,716 null
readings and 932 negative net readings. Removing 48 flagged quarters from
each zone gave MAEs of €71.76 for joint and €66.71 for the combined case.

## Where the error changes

**Thermal costs and high prices.** Including carbon in the gas proxy lowered
price MAE by €7.64/MWh relative to the zero-carbon sensitivity. Changing
only the efficiency assumption from 56% to 48% lowered it a further
€3.86/MWh. But the lower-efficiency case increased generation error by
13.06% and spread MAE to €20.69 versus the better control's €19.07/MWh.
It also pushed the Danish spread error to €29.88/MWh. A lower price error
alone provides no evidence of the actual plant mix.

Of 39,493 observed prices above €160/MWh the joint model identified only
77, all at the shortage penalty. In 21,103 misses no available system offer
exceeded €160/MWh. The 48% diagnostic detected 13,322, including 13,245
below the penalty. The combined eligible case detected only 1,686 and its
high-price conditional bias remained −€117.90/MWh.

**Negative prices.** The joint model missed all 3,238. In 2,925 misses
local generation exceeded available negative-bid MW. The combined low
segment and reservoir case detected 76 with 16 false alarms. In 2,588
of the remaining 3,162 misses local generation still exceeded negative-bid
supply. These counts do not identify missing plant offers or a unique
market-clearing cause.

**Denmark and regional warnings.** The combined case worsened DK2 price
MAE from €75.31 to €78.53/MWh and DK1 minus DK2 spread MAE from €13.29
to €23.68/MWh. Summer DK2 worsened 13.11%. Widening only the westbound
limit reduced joint spread error on that border to €11.77/MWh but raised
European price MAE to €71.63/MWh. The experiment cannot verify the
available transfer capacity. The original model reached its westbound
limit in 2,454 quarters, versus 2,366 under the wider limit.

Removing thermal headroom was the only change with five-week price
regressions above 5%. All seven Italian bidding zones worsened by
17.9–24.5%. The combined eligible case had individual weekly warnings in
DK2, LT, LV, NO1, NO5 and SE4 on 6–12 July and in DK2 on 20–26 July.
The scorecard lists every warning by case, period and signed border,
including the separate March check.

**Provisional Spain.** The combined case reduced Spanish MAE from €50.78
to €49.73/MWh. The common solar profile captured €47.22/MWh at observed
prices, €53.31 in joint and €49.78 in the combined case. The buyer's
target zone remains unconfirmed.

| Period | Weeks | Joint price MAE | Reservoir and low segment | Gas at 48%, diagnostic |
| --- | ---: | ---: | ---: | ---: |
| Spring | 1 | 43.01 | 39.62 | 34.48 |
| Summer | 3 | 58.91 | 54.35 | 43.22 |
| Autumn | 1 | 138.06 | 129.35 | 89.18 |
| Winter | 0 | — | — | — |
| March, separate | 1 | 44.10 | 39.75 | 35.76 |

## Physical balance and next hypothesis

All cases kept fixed schedules and reconciled area balances to within
5 × 10⁻¹¹ MW. The joint model generated 277,737,582.69 MWh against
278,235,619.40 MWh of demand, with 994.60 MWh of artificial absorption
and no artificial supply. Pumped storage and batteries supplied
724,297.41 and 42,835.82 MWh respectively. Only the Norwegian zones
reported pumping separately, totaling 56,160.76 MWh. The controls do
not track a physical storage inventory.

Independent transport bounds explained the modeled shortfalls. Of
499,031.31 MWh in joint, allowing fixed transfers to shrink could remove
at most 93,370.61 MWh. At least 405,660.70 MWh remained under the modeled
capacity assumptions. Removing the thermal margin raised the mandatory
shortfall to 584,256.11 MWh. No unexplained shortfalls appeared. The
calculation cannot establish actual market scarcity.

For G06, joint MAE for changes between consecutive valid non-proxy
observations was 53.35, 105.70 and 76.30 MW per 15-, 30- and 60-minute
step. The combined case reduced these to 51.94, 104.97 and 74.20 MW.
Across 418,745 valid quarter-hour pairs it identified five of 1,729
observed zero-to-positive transitions, with 2,599 false alarms. These are
country and fuel aggregates. Unit commitment and ramp limits cannot be
identified from them alone.

The next price hypothesis is that jointly dated gas and coal costs with
verified plant availability can reduce high-price misses while protecting
dispatch accuracy. Test this in a separate registration when the missing
source evidence is available. The [reproduction and rollback guide](price-formation-v2-reproduction.md)
lists the commands, private artifacts and limits.
