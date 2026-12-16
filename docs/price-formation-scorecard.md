# G02 matched historical scorecard

**Retain the 47-area incumbent. No region qualifies.** The
[aggregate scorecard](benchmarks/formation-matched-v1.json) compares the national
control, joint incumbent and frozen water-median candidate on the same observations.
The five development weeks show **5.95%** lower price MAE against a proposed 15%
target. Free-exchange MAE increases **2.40%**, above the proposed 2% limit.
The sample has no winter week, contains missing generation readings and has already
been used for development. It cannot establish a fresh effect or support a paired
95% acceptance interval. The trial remains closed.

## Where the averages change the picture

Price MAE and candidate bias are in €/MWh. Bias is simulated minus observed.
The dispatch columns show the candidate's percentage change in native MAE
against the joint model. A positive change means more error.

| 2026 sample | Weeks | National price | Joint price | Candidate price | Bias | Generation | Exchange |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Spring | 1 | 43.97 | 43.01 | 41.03 | −1.83 | +2.42% | +1.71% |
| Summer | 3 | 60.91 | 58.91 | 55.41 | −25.64 | −1.02% | +2.27% |
| Autumn | 1 | 139.74 | 138.06 | 129.22 | −119.73 | +0.89% | +3.41% |
| Winter | 0 | — | — | — | — | — | — |
| **Five-week regression** | **5** | **73.29** | **71.56** | **67.30** | **−39.70** | **+0.01%** | **+2.40%** |
| March, separate | 1 | 48.92 | 44.10 | 40.24 | −4.76 | −0.78% | +3.20% |

The candidate misses all 3,238 negative prices. It identifies 1,686 of 39,493
prices above €160/MWh (4.27% recall), including 77 hits at the shortage penalty.
The high-price group contributes 60.96% of the absolute price error. Its conditional
bias is −€117.88/MWh. The penalty cases are disclosed separately.

**Regional risk.** No five-week zonal price MAE increases by more than 5%.
DK2 deteriorates 4.58% overall and **14.47% in summer**. The aggregate signed
spread MAE falls from €19.52 to €17.07/MWh. Yet DK1 minus DK2 worsens from
€13.29 to €22.65/MWh, an increase of 70.48%. In summer the Danish spread error
increases 109.11%. It exceeds the 5% warning level in every known week. The
spread warnings are descriptive. The registered aggregate spread gate still
uses the better control. The [Danish flow analysis](price-formation-diagnostics.md#denmark)
explains why this corridor warrants attention.

| Week beginning, UTC | Zone price MAE increases above 5% | Signed spread MAE increases above 5% |
| --- | --- | --- |
| 18 May | None | DK1–DK2 |
| 6 July | DK2 27.58%, LT 17.76%, LV 17.76%, NO1 29.13%, NO5 57.02%, SE4 21.91% | DK1–DK2 |
| 20 July | DK2 15.76% | DK1–DK2 |
| 24 August | None | DK1–DK2, NO1–NO3, NO3–NO5 |
| 9 November | None | DK1–DK2 |
| 23 March, separate | None | DK1–DK2 |

**Spain is provisional.** The candidate reduces its five-week price MAE from
€50.78 to €50.52/MWh. Observed and candidate solar capture prices are €47.22
and €52.94/MWh. The spring pair is €13.04 and €45.35/MWh and the autumn pair
is €99.46 and €73.20/MWh. The aggregate masks seasonal errors of opposite
sign. The calculation uses the same joint available-offer MW profile for
every model. Zero profile volume gives no estimate. No site or customer
assumption is inferred.

## What was checked

The [reconstruction](../scripts/formation_matched.py) verifies the frozen
input hashes and source trees, matches all 672 UTC quarters in each week and
checks the 38 EICs, auction sequences, 17 signed spreads, 27 free commercial
corridors and common capture weights. It re-solves the two controls and
nominee and compares the resulting full and clean prices, tails, capture
values and physical accounting with the original runs. Both reconstructions
matched exactly. Reported run times come from the original experiment.

The [native and shortage evidence](price-formation-dispatch.md) is bound to
the same comparisons by file and content hashes. Each nominee quarter is now
checked individually against the independent joint shortage minimum. The
inputs affecting that minimum are identical. There are zero unexplained
quarter-level gaps above 0.00001 MW for any of the three models. This
conclusion applies within the modeled transport constraints.

All 127,680 prices remain in the primary five-week sample. The diagnostic
union removes 48 quarters from the clean sensitivity. The candidate's price
MAE is €67.57/MWh on the common clean sample with equal weekly weights.
Only three weeks have flagged observations. For this subset the equal-week
MAE and regional flags are undefined. Pooling the 1,824 flagged price cells
gives €90.92/MWh for the candidate and €102.70/MWh for joint. These figures
cannot replace the full-sample comparison.

The [aggregation code](../scripts/formation_scorecard.py) retains every
denominator. It calculates weekly MAE and bias, conditional errors and event
rates by observation and descriptive capture prices by energy. The
[synthetic tests](../tests/test_formation_scorecard.py) exercise a complete
four-season comparison and loss of a native interval. They establish the
calculation only. The reader rejects sealed or reserved dates. Access, power,
permissions and the four entrant locks remain governed by the
[registration](validation-protocol.md) and [source review](price-formation-sources.md).
The [decision, next hypothesis and rollback](price-formation-decision.md)
remain unchanged.

## Reproduce locally

Use the G01 environment, original development archives and previously verified
native and shortage outputs. The historical comparison requires the unmodified
`development-02`, `panel-01.json`, `native-02/details.json` and
`shortage-02/events.json` artifacts under the directory below. Use unused output
paths for each run. These commands do not make network requests.

```powershell
$dir = 'outputs/data-foundation/g02'
python -B -m scripts.formation_matched --folder "$dir" --output "$dir/matched-repeat.json"
python -B -m scripts.formation_regression --matched "$dir/matched-repeat.json" --output "$dir/scorecard-repeat"
python -B -m pytest -q tests/test_formation_matched.py tests/test_formation_scorecard.py tests/test_formation_criteria.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

The matched file contains the six weekly records, area reconciliation and
diagnostic timestamps. The private `groups.json` contains per-zone, per-border
and seasonal results for the full, clean and flagged samples. The aggregate
`report.json` binds both files to the candidate, control and code hashes.
The same report and private records reproduced byte for byte in separate runs.

The G02 checks passed 159 focused tests. The full suite passed 1,028 tests.
The foundation verifier confirmed agreement across 25 reports, a sealed
forecast holdout and unverified pilot release.
