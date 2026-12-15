# G02 dispatch at native resolution and the minimum shortfall

**Retain the 47-area incumbent.** This review checks the same [frozen nominee](price-formation-decision.md)
and two controls on the six known development weeks. No fresh outcome entered the
calculation. No prices, bids, limits, ranking rules, release criteria or source
permissions changed.

## Generation and free commercial exchanges

The controls use 15-minute dispatch. Some observations span two or four model
quarters. The [original comparison](benchmarks/formation-development-v1.json)
measures errors on the quarter grid, holding a coarser reading within its interval.
The [native comparison](benchmarks/formation-native-v1.json) first averages each
model's MW over the original reporting interval. It then computes **one** signed
and absolute error for that observation. Both calculations reproduce independently.
Use the native calculation to describe measured dispatch accuracy. Preserve the
original historical experiment for selection and regression.

The table covers the five development weeks of 18 May, 6 July, 20 July, 24 August
and 9 November 2026 UTC. Each row gives equal weight to weekly MAEs in MW. The
cadence breakdowns use their own denominators. Generation excludes the frozen
realized-output proxies. Every model uses identical observations.

| Product | Expected | Matched | National | Joint | Water median |
| --- | ---: | ---: | ---: | ---: | ---: |
| Generation, 15 minutes | 426,720 | 420,019 | 523.93 | 528.90 | 529.17 |
| Generation, 30 minutes | 14,784 | 13,846 | 588.61 | 588.61 | 588.61 |
| Generation, 60 minutes | 51,576 | 51,567 | 212.08 | 209.64 | 208.10 |
| **Generation, all native observations** | **493,080** | **485,432** | **492.37** | **496.47** | **496.52** |
| Generation, common clean observations | 486,018 | 478,521 | 491.78 | 495.61 | 495.75 |
| **Free exchanges, 15 minutes** | **90,720** | **90,720** | **1,137.20** | **1,138.80** | **1,166.11** |
| Free exchanges, common clean observations | 89,424 | 89,424 | 1,135.74 | 1,134.55 | 1,160.84 |

The nominee gains on hourly observations and loses on the larger quarter-hourly
group. Counting every native observation once reverses the small aggregate generation
gain in the original comparison. The increase is 0.048 MW, or **0.0097%**. The
free-exchange increase remains **2.3982%**, above the proposed 2% limit. These
development comparisons cannot promote a model. March stays separate and there
is no historical winter estimate.

### Coverage and clock checks

- Reconstruct generation from the verified Energy-Charts public_power and Elexon
  FUELHH files. Keep the latest archived GB publication per fuel and interval.
  Require both CCGT and OCGT when summing gas. These archives provide no proof of
  the first publication. Validate every usable reading against the historical
  panel, including all 653,979 expanded non-proxy quarters.
- Retain 6,716 blank readings and 932 negative GB pumped-storage readings in the
  missing denominator. A negative net reading cannot identify gross production.
  No native timestamp was absent within the included series. The largest blank
  counts were Italian pumped storage (2,070), Italian batteries (1,856) and
  Norwegian pumped storage (1,429). Keep missing labels unresolved until a
  consistent eligible gross-output series is verified.
- Keep the original country and fuel membership for each week. The report lists
  entire series outside that matched panel separately. The 493,080 expected
  readings cover only the included series. This does not establish complete
  prospective coverage. A failed native comparison cannot enter a fresh score.
- Verify all 27 free corridors directly against 15-minute cbet records, using the
  original reporter priority, direction, GW to MW conversion and paired timestamps.
  Exclude fixed trades. Negative signed transfers remain valid.
- If any model quarter in an observation belongs to the common diagnostic union,
  assign the whole interval to the flagged subset. Keep it in the primary sample.
  An empty weekly subset gives no estimate. The full report preserves weekly
  counts, seasonal comparisons and bias. The private detail file gives counts
  by series, interval, model and diagnostic subset.

Each of two runs solved all 12,096 quarter-hour problems across the three cases.
Before evaluating native losses, the [runner](../scripts/formation_native_replay.py)
checked the original input signatures and matched the full and clean historical
price, spread, capture and dispatch scores. The detailed native records and summaries
were identical in both runs. The summary SHA-256 is
`657353c6f0f71170234e0dfaafa8c4510f309582e60ebdd38d1913d744324772`.

## Minimum system shortfall

The [accounting design](../data/validation/formation-shortage-audit-v1.json)
was committed at `9a1b62a` before calculation. The
[solver](../scripts/formation_shortage.py) minimizes total area deficits in
MW without using the cleared prices or the bids. For each area, deficit is at
least zero and at least demand plus net exports less total available offers.
The optimization allows surplus disposal. Each link carries exactly the same
signed flow at both ends. Demand, capacities and all free transfer bounds are
held fixed. This is a feasibility calculation on the transport model.

For each positive interval, a feasible flow gives an upper bound on the minimum
deficit. Independently, for a group of areas, demand less available offers plus
minimum required net exports gives a lower bound. Internal flows cancel. The
calculation verifies that these bounds agree within 0.00001 MW. For zero-deficit
intervals the archived transfers and an empty cut certify zero. The same test
applies after relaxing the fixed schedules. Two runs agreed on the 7,736
positive-shortfall records across both controls and all six weeks. The second
also breaks down the export accounting within the certified cut.

### How much do fixed schedules explain?

The [five-week results](benchmarks/formation-shortage-v1.json) are identical at
the displayed precision for both controls. Numbers are in MWh.

| Calculation | Shortfall or relief |
| --- | ---: |
| Recorded unserved demand plus artificial supply | 499,031.31 |
| Certified minimum with the original fixed schedules | 499,031.31 |
| Earlier local relief from removing positive net exports | 75,426.16 |
| Local relief from removing gross exports while keeping all receipts | 93,476.27 |
| Local relief unavailable when both ends must balance | 105.66 |
| **Maximum simultaneous relief** | **93,370.61** |
| **Minimum remaining with optional fixed transfers** | **405,660.70** |

The earlier estimate in the [historical diagnostics](price-formation-diagnostics.md)
subtracts only positive **net** exports within each short group. A group can import
from one neighbour while sending power to another. Counting the removable gross
exports raises the local upper bound by 18,050.11 MWh. The difference comes from
Kosovo (11,981.65), Switzerland (5,571.78) and Montenegro (496.68).

The simultaneous calculation lets every fixed transfer shrink toward zero
without reversing or exceeding its scheduled amount. A sending area cannot
keep a receipt available to the buyer after curtailing the corresponding export.
On 27 August 2026 from 18:00 to 19:00 UTC, the four local bounds overstate
attainable relief by 105.66 MWh in total. The only nonzero fixed transfer
between the affected groups was from Montenegro to Italy. No other interval
requires this adjustment. These local breakdowns do not assign a unique optimal
redispatch to each link.

The resulting upper bound is **18.71% of modeled shortfall**. Of the 3,360
regression quarters, 3,266 have shortages. The optional-transfer bound reduces
the minimum in 1,291 and removes it in only eight. The remaining deficit depends
on the included offers, geographic coverage and other assumptions, so it
cannot establish actual system scarcity. The hypothetical curtailment grants
no right to change a schedule. The [regional source checks](price-formation-sources.md)
and historical boundary limitations still apply.

The frozen nominee changes only Norwegian reservoir prices. Its capacity,
demand, transfer bounds and network match the joint model exactly, so the same
minimum applies. Its verified weekly shortage totals match the sum of those
bounds to within 0.000001 MWh. This comparison checks the candidate's weekly
totals and both controls' quarter-level certificates. No new candidate was
selected. The original plant availability and storage limitations remain.

## Reproduction

Use the [G01 environment](validation-protocol.md), the original private inputs
and unused output directories. Both commands run offline and accept only the
historical study through the pinned plan. Keep local event and series details
private. Only aggregate summaries are checked in.

```powershell
$dir = 'outputs/data-foundation/g02'
python -B -m scripts.formation_native_replay --folder "$dir/development-02" --panel "$dir/panel-01.json" --output "$dir/native-repeat"
python -B -m scripts.formation_shortage --folder "$dir/development-02" --panel "$dir/panel-01.json" --output "$dir/shortage-repeat"
python -B -m pytest -q tests/test_formation_native.py tests/test_formation_shortage.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

The shortage report SHA-256 is
`200777f418b90d814df203a91f562d5f673d35f1d95e67b045461f43f497521a`.
The native and shortage reports also bind their private details using
`scripts.formation_plan.digest` over canonical JSON.

The 128 focused checks and 997 full-suite tests passed. The foundation verifier
reported agreement across 25 reports, a sealed forecast holdout and unverified
pilot release. The [trial prerequisites](price-formation-readiness.md) remain open.
