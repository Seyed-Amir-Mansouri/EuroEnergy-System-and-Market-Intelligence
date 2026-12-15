# G02 price formation diagnostics

The incumbent remains in use. These are historical development results for the
[G01 controls](validation-protocol.md). No new model has been selected or evaluated on
the registered component panel. The separate forecast holdout remains sealed.

## Reproduce

Use the local archives and Python environment in the [validation protocol](validation-protocol.md).
Choose fresh private paths for both reports. Nothing in these commands downloads a new vintage.

```powershell
python -B -m scripts.price_formation_diagnostics --output outputs/data-foundation/g02/prices-repeat.json
python -B -m scripts.formation_balance --output outputs/data-foundation/g02/balance-repeat.json
python -B -m pytest -q tests/test_formation_balance.py tests/test_price_formation_diagnostics.py tests/test_validation_controls.py
```

The [frozen manifest](benchmarks/validation-baseline-v1.json) pins the six comparisons.
Each comparison binds the price, offer, exchange, clearing and summary tables.
The reader checks the calibration and replay dates before reading the tables.
Two builds produced these SHA-256 digests in the documented environment.

| Private JSON | SHA-256 |
| --- | --- |
| Prices | `a4d96afe883c9b552e715feb6e948de29089fcca6f97f68a3162e4439468a03b` |
| Balance | `d59724260ff4852ea9b704f2e41d5a18b40910d2985956a09a3de7808270f436` |

March is separate. The pooled figures below cover the weeks starting 18 May,
6 July, 20 July, 24 August and 9 November 2026 UTC. Each has 672 quarters. The
full price comparison has 127,680 zone-quarters and 57,120 signed spread observations.
The common diagnostic exclusion removes 48 quarters and retains 3,312.
National prices are repeated across the corresponding price zones on the same panel.
The reports include all zones, ordered pairs, both samples and all six weekly breakdowns.

## Why the tails matter

| Full sample, €/MWh | Joint | National |
| --- | ---: | ---: |
| Price MAE | 71.56 | 73.29 |
| Bias, model minus observation | −38.66 | −36.01 |
| MAE when observed price exceeds €160/MWh | 137.41 | 137.69 |
| MAE at negative observed prices | 54.42 | 59.89 |
| MAE between €0 and €160/MWh inclusive | 41.59 | 43.86 |

- **Upper tail.** The 39,493 observations above €160/MWh account for 59.40% of
  joint absolute error. In November the share reaches 90.42%. Both controls miss
  39,416 of those observations. All 77 hits come from eleven August quarters
  across seven Italian zones at the €4,000/MWh shortage penalty. Neither control
  reproduces high prices with ordinary marginal generation. One joint offer
  above €160/MWh was available during these weeks. The November SE4 reservoir
  offer at €264.83/MWh dispatched zero. Counting the highest bid alone would
  therefore overstate the effective range of the price model.
- **Negative prices.** Both controls miss all 3,238 observations. In the joint
  dispatch no such cell has unused negative-price offers in its own area.
  In 2,925 cells local generation exceeds all available negative offers. The model
  limits wind and solar using realized production. Lowering a fully dispatched
  bid alone would leave the next required unit in the stack. Investigate supply
  volumes, flexibility and import constraints alongside offer prices. This
  diagnostic conditions on the cleared flows and cannot identify actual bids.

## Dispatch and boundary schedules

For every area and quarter, generation plus unserved demand and artificial supply
equals demand plus net exports and artificial absorption. Fixed and free trades
cancel separately across the system. The largest absolute residual in the six
weeks and both controls is below 0.000000001 MW. Every offer and flow stays within
its recorded bounds. The measured quantity here is feasible offer power for each
quarter. Summing it in MWh does not imply continuous availability.

| Five-week totals, MWh | Joint | National |
| --- | ---: | ---: |
| Demand | 278,235,619.40 | 278,179,458.94 |
| Generation | 277,737,582.69 | 277,681,422.23 |
| Pumped storage discharge included in generation | 724,297.41 | 676,664.53 |
| Battery discharge included in generation | 42,835.82 | 22,680.35 |
| Artificial supply | 0 | 0 |
| Artificial absorption | 994.60 | 994.60 |
| Unserved | 499,031.31 | 499,031.31 |

The joint replay includes 56,160.76 MWh of separately reported Norwegian pumping
in demand. The other Norwegian load differs from the national total by −0.3075 MWh.
Other countries together have no net demand difference. Missing separate pumping
records remain null. The historical dispatch represents battery and pumped storage
discharge as offers without a tracked energy inventory. The registered comparison
must preserve that limitation in the controls.

A connected group of short or penalty-priced areas cannot serve more than its
available power plus the most it could import. Cancel internal transfers, retain
signed fixed schedules and allow free imports up to every incoming bound.
The positive remainder of demand is a lower bound on modeled shortage. Disjoint
groups prevent counting a penalty propagating through connected areas more than once.
The gap between this bound and recorded shortage is below 0.00000001 MW for
every group in the six weeks. Likewise, compulsory imports above demand plus
maximum possible exports explain every MWh of artificial absorption.

| Five-week group | Unserved MWh | Reduction if positive fixed net exports were removed locally, MWh |
| --- | ---: | ---: |
| Ireland | 289,409.69 | 413.98 |
| Moldova | 77,507.00 | 2,640.00 |
| Switzerland | 65,693.21 | 58,623.42 |
| Kosovo | 58,197.74 | 8,138.00 |
| Montenegro | 6,107.44 | 5,610.76 |
| Italy | 2,116.23 | 0 |

Both control geographies yield the same group totals. Removing only positive net
exports reduces the local lower bounds by 75,426.16 MWh. This sensitivity holds
imports and neighboring assumptions fixed. The remaining 423,605.15 MWh is
conditional on the available offers, the geographic boundaries and the external
schedules. It cannot establish genuine physical scarcity. Ireland merits particular
attention given the [national versus all-island boundary](source-inventory.md).
In Italy all seven zones shared the penalty but only four shed load. Across those
eleven quarters the model had 101,099.025 MWh of offers, 5,841.25 MWh of fixed
imports and 15,801.50 MWh of maximum free imports against 124,858 MWh of demand.

## Denmark

Positive transfer means DK1 to DK2. Spreads are DK1 minus DK2. The joint model
averages +€5.95/MWh against −€2.53/MWh observed. The national spread is zero.

| Great Belt schedule | Quarters | Modeled price splits | Joint spread MAE | National spread MAE | Contribution to extra joint MAE |
| --- | ---: | ---: | ---: | ---: | ---: |
| −180 MW | 2,454 | 1,762 | 13.62 | 3.36 | 7.493 |
| Interior | 92 | 0 | 4.88 | 4.88 | 0 |
| +180 MW | 814 | 592 | 13.22 | 8.64 | 1.110 |
| All | 3,360 | 2,354 | 13.29 | 4.68 | 8.603 |

All error columns are €/MWh. The westbound limit accounts for 87.1% of the
additional spread MAE and €8.13/MWh of the €7.87/MWh extra DK2 price MAE.
The other periods partly offset the latter. The clean sample retains a spread
MAE gap of €8.73/MWh. Binding at a proxy capacity does not establish actual
congestion. Prior [March](nordic-domain.md) and [August](nordic-independent.md)
cases worsened Great Belt meter errors under wider transfers. Isolate the
transfer assumption while holding offers fixed and keep the meter risk visible.

## Decision

Keep both controls unchanged. These calculations are descriptive and have no
independent uncertainty interval. The next step is a predeclared comparison of
offer costs and quantities, water values and transfer assumptions. Preserve the
[development ranking and trial locks](../data/validation/design-v1.json).
To reproduce the incumbent, rerun the documented G01 scorecard in a new private
directory. No production settings or registered inputs have changed.

## Solver and dispatch reproduction

The [historical cost inventory](price-formation-inputs.md) is a separate check.
Neither command below reads a new cost source. Both use the G01 environment.

```powershell
python -B -m scripts.formation_clearing --output outputs/data-foundation/g02/clearing-repeat.json
python -B -m scripts.formation_panel --output outputs/data-foundation/g02/panel-repeat.json
python -B -m pytest -q tests/test_formation_panel.py
```

The first command rebuilds every 15-minute linear program using the recorded demand,
offers and corridor bounds. It compares all area prices, dispatch, flows, unserved
load, artificial energy and residuals with the solved tables. Across 8,064 solves,
all 322,560 modeled area prices matched exactly. The largest dispatch or exchange
difference was below 0.000000001 MW. The first run spent 37.4 seconds solving the
six joint weeks and 33.1 seconds solving the national controls. Timings include
model construction and exclude input verification and scoring. They vary by run.

The second command verifies source manifests, reads the original generation and
trade observations and rebuilds all five score families for both controls.
The profile capture price in each zone is the sum of price times available energy
divided by the sum of available energy. Identical joint solar, onshore wind and
offshore wind profiles weight each price series. Zero profile volume gives a null
price. Availability can be reconstructed or allocated production. These measures
describe model profiles and carry no claim about a customer's metered capture.

| Five-week dispatch metric | Matched | Missing in panel | Joint MAE, MW | National MAE, MW |
| --- | ---: | ---: | ---: | ---: |
| Country and fuel | 976,849 | 8,975 | 288.90 | 287.13 |
| Excluding realized production proxies | 653,979 | 8,613 | 431.51 | 428.86 |
| Free commercial exchange | 90,720 | 0 | 1,138.80 | 1,137.20 |

These are pooled cells. Missing and negative net production observations provide
no gross output label. Both controls use identical masks. The weekly score records
retain the exclusions and the common diagnostic sensitivity. The panel JSON
has SHA-256 `378d5a28d83151c93ab72d2042e3ee703a4d0714638e97c56b0b5f59f4d34d74`.
