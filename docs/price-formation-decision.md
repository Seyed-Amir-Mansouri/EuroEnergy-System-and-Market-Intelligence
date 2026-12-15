# G02 price formation decision

## Decision and scope of the freeze

**Retain the incumbent.** The registered five-week ranking nominates
`water_median` for G02. Its historical price improvement is **5.95%**, below
the 15% target. Free-exchange error increases **2.40%**, above the 2% limit.
The fresh comparison is pending with zero eligible trial blocks.
No zone qualifies. No defaults, release rules or calendar dates have changed.

The [machine-readable record](benchmarks/formation-development-v1.json) fixes the
development nomination to the implementation tree, inputs, controls and configuration
SHA-256 `7bf6e3dc0fde9b0e1b41b38939efd4ae955ee20b60698e7e8ac00987d586b3f8`.
The only model change replaces the flat B12 reservoir bid in each Norwegian zone
with the prior seven-day median for that zone. A single bid per area suffices
for this hypothesis. The parameters are deterministic. This nomination is separate
from the pending all-entrant trial lock.

## Evidence and scope

This record covers historical development only. The [G01 controls](validation-protocol.md)
remain unchanged. The [price and energy audit](price-formation-diagnostics.md) describes
the €160/MWh tail, negative prices, Danish spreads and the modeled shortages. The
[cost input record](price-formation-inputs.md) gives the exact dates, rights and timing
limits for the private inputs.

The [registration](../data/validation/formation-development-v1.json) at `3330ec0`
fixes every configuration digest, rationale, interaction, ranking rule and exclusion.
The [solver experiment](../scripts/formation_development.py) at `6cee3c8` freezes its
implementation hashes before solving. The [ranking](../scripts/formation_selection.py)
at `2a7bfba` requires all weeks and all cases. March is a separate check.
No protected or prospective week enters the workflow. No purchases or external
publication were made.

### Reproduce locally

Use the [documented G01 environment](validation-protocol.md). The commands assume
the original private archives, including the six verified gas receipts. Each output
path must be new. Weekly files contain the full and common clean samples, all 38
zonal and 17 spread scores, wind and solar profile capture prices, dispatch and trade
errors, coverage, diagnostics, area balances, boundary calculations and solve times.

```powershell
$dir = 'outputs/data-foundation/g02/repeat'
python -B -m scripts.formation_plan
python -B -m scripts.formation_panel --output "$dir/controls.json"
python -B -m scripts.formation_development --output "$dir/experiment"
python -B -m scripts.formation_selection --folder "$dir/experiment" --panel "$dir/controls.json" --output "$dir/decision.json"
python -B -m scripts.formation_power --folder "$dir/experiment" --panel "$dir/controls.json" --output "$dir/sensitivity.json"
python -B -m pytest -q tests/test_price_formation_diagnostics.py tests/test_formation_balance.py tests/test_formation_commodities.py tests/test_formation_panel.py tests/test_formation_plan.py tests/test_formation_alternatives.py tests/test_formation_selection.py tests/test_formation_power.py tests/test_validation_controls.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

The first attempt at `development-01` failed before any solves because the reader
looked under `data/eex` instead of `data/raw/eex`. That incomplete directory is
excluded. The corrected run uses `development-02`. A directory without
`completed.json` or with different code, cost inputs, comparison hashes or
case membership fails verification. Wall-clock timings vary and are included in
output digests.

### Mechanisms tested

- **Water median** bids each Norwegian reservoir at its own previous seven-day
  median. **Water blocks** pairs prior production and price quantiles using
  the [earlier Norwegian method](nordic-domain.md). Both preserve available MW.
- **Baseload** allocates the tenth percentile of prior nuclear, geothermal and
  waste production at the previous [−€5/MWh sensitivity](offer-sensitivity.md),
  leaving the balance at the original bid. Denmark's waste series and Spain's
  nuclear and waste series lack complete prior observations for 9–15 November.
  These three pairs retain their original bids. The corresponding calibration
  period was 2–8 November 2026 UTC. The only combination adds this tranche to
  the water blocks.
- **Renewable headroom** adds 15% to the reference wind and solar availability proxy.
  **Great Belt** replaces only the ±180 MW proxy with the nominal ±600 MW envelope.
  Neither sensitivity represents published day-specific availability.
- **Gas single** uses the preceding complete gas days and a volume-weighted
  carbon auction price in the EU and Norway. Gross-basis gas pricing and
  the net-to-gross conversion are assumptions. The efficiency is 56%.
  **Gas blocks** replaces the final one eleventh with a 42% efficiency
  open-cycle offer. Reference variable costs are used at face value without
  inflation adjustment. No plant-level fuel mix, hedging or bidding strategy
  is inferred. Both gas cases, renewable headroom and the transfer sensitivity
  are excluded from selection by design.

## Five-week comparison

The table gives equal weight to each of five weekly means. Price, spread and Spain
errors are MAE in €/MWh. Generation excludes realized production proxies and is
measured in MW, as is free commercial exchange. Run time covers clearing alone in
seconds. Smaller errors are better.

| Case | Price | Spread | Spain | Generation | Exchange | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| National control | 73.29 | 19.07 | 50.84 | 428.71 | 1,137.20 | 29.8 |
| Joint control | 71.56 | 19.52 | 50.78 | 431.42 | 1,138.80 | 35.2 |
| **Water median** | **67.30** | **17.07** | **50.52** | **431.10** | **1,166.11** | **35.6** |
| Water blocks and baseload | 69.52 | 19.54 | 50.01 | 416.03 | 1,138.69 | 38.1 |
| Water blocks | 69.63 | 19.45 | 50.56 | 419.83 | 1,137.27 | 37.7 |
| Baseload | 71.39 | 19.55 | 50.12 | 424.28 | 1,134.81 | 37.1 |
| Renewable headroom, diagnostic | 69.91 | 19.62 | 51.34 | 444.37 | 1,141.51 | 35.2 |
| Great Belt, diagnostic | 71.63 | 19.42 | 50.78 | 431.90 | 1,140.88 | 35.0 |
| Gas single, diagnostic | 54.53 | 20.39 | 38.73 | 481.91 | 1,159.02 | 34.4 |
| Gas blocks, diagnostic | 54.47 | 20.39 | 38.73 | 480.69 | 1,151.82 | 37.0 |

**Price distribution.** The water median reduced MAE in all five weeks, by
€1.99 to €8.84/MWh. Its overall bias worsened from −€38.66 to −€39.70/MWh.
Of 39,493 observations above €160/MWh it identified 1,609 below the shortage
penalty plus 77 penalty cases, with 407 false alarms. It missed all 3,238
negative observations. The baseload case identified 76 with zero false alarms.
Renewable headroom identified eight and produced 163 false alarms.

**Where results differ.** Water median improved 37 of 38 zonal price MAEs.
DK2 worsened by 4.58%, below the 5% flag. Its DK1 minus DK2 spread MAE rose
from €13.29 to €22.65/MWh, despite the overall spread improvement. Both water
block cases flag DK2, NO1 and NO5. Wider Great Belt limits alone reduced Danish
spread MAE to €11.41/MWh but slightly worsened European price and exchange errors.
The full [record](benchmarks/formation-development-v1.json) lists flags for each case.

**Spanish capture profile.** Weighting by the same five-week joint solar energy,
observed, incumbent and water-median prices were €47.22, €53.31 and €52.94/MWh.
For onshore wind they were €122.95, €81.70 and €81.73/MWh. Offshore wind has zero
profile volume here. No capture is reported for that profile. Spain is provisional,
with no customer contract or meter implied.

**Supply and coverage.** Both joint and water median retain 499,031.31 MWh of
modeled shortfall, zero artificial supply and 994.60 MWh of artificial absorption.
The maximum balance residual is below 0.000000001 MW. The unexplained amount
is below 0.000000001 MWh. The full sample includes 127,680 prices, 57,120
spreads, 653,979 non-proxy generation observations and 90,720 exchanges.
The [control audit](price-formation-diagnostics.md) describes 8,613 unavailable
non-proxy generation cells. All cases share the same observations. Excluding
48 diagnostic quarters leaves 125,856 prices and MAEs of €71.76 for joint and
€67.57/MWh for water median. The six runs took 486.6 seconds in total,
including 421.4 seconds of market solving. Other local tests ran concurrently
for part of this time. No ranking tie required timing.

### Uncertainty and next evidence

| Known 2026 period | Weeks | Joint price MAE | Water median price MAE |
| --- | ---: | ---: | ---: |
| Spring | 1 | 43.01 | 41.03 |
| Summer | 3 | 58.91 | 55.41 |
| Autumn | 1 | 138.06 | 129.22 |
| Winter | 0 | — | — |
| March, separate | 1 | 44.11 | 40.24 |

These five observed development weeks cannot establish independence or seasonal
power. No 95% trial interval is available. The [synthetic rehearsal](../scripts/formation_power.py)
uses pooled residuals around a proportional improvement, 500 simulated samples
per setting, and the G01 seasonal bootstrap of 20,000 draws each. At a simulated
zero effect the lower endpoint was positive in 8.6% of independent runs and
23.2% with one repeated pair per season incorrectly treated as independent.
Neither setting cleared both the positive bound and 15% threshold at zero effect.
With a simulated 15% effect both criteria held in 53.2% and 50.8% respectively.
This exercise highlights sensitivity to dependence and the decision boundary.
It cannot validate power for the future panel or substitute for observed weekly losses.

The [G01 protocol](validation-protocol.md) still requires approved thresholds,
permitted source versions and timing, verified dependence and power, evidence of
access history and all four entrant locks before 1 January 2027 UTC. The assembled
entrant is outside this goal. Keep every 2027 component and integrated week
reserved. A missed lock or exposed outcome requires new registered dates.
If the effect cannot be resolved, register a larger seasonal panel before access.
Keep the separate 13 April–10 May 2026 DE-LU forecast holdout sealed.

**Next hypothesis.** Dated gas and carbon proxies improve prices by 23.88% in
the segmented case and account for 8,260 sub-penalty high-price hits. Non-proxy
generation MAE worsens by 11.42% and the Danish spread error nearly doubles.
A single gas block comes within €0.06/MWh of that price MAE. Investigate dated
relative fuel costs across coal and gas, supported plant efficiency and available
capacity before adding operating constraints. These results do not isolate a
commitment or ramping error. The current registration allows no further tuning.

**Rollback.** Production continues to use the original joint model. To replay
the incumbent from the pinned control archives without a candidate, use a fresh path.

```powershell
python -B -m scripts.formation_clearing --output outputs/data-foundation/g02/incumbent-repeat.json
```

All 922 tests passed in the documented environment. The foundation verifier
confirmed agreement across 25 reports, a sealed forecast holdout and unverified
pilot release.
