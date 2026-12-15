# G01 decision | 15 December 2026

**Accept version 1 for internal benchmark verification. Retain the 47-area incumbent and
the 33-area national control.** The engineering decision covers reproduction, collection
and test design. No new market model was submitted. Fresh accuracy, investment suitability,
commercial use and pilot release remain unevaluated. No customer has signed off on a site,
tolerance or contract.

## Evidence reviewed

| Check | Result |
| --- | --- |
| [Historical scores](validation-baseline.md) | Two separate processes per reader matched the published hashes. March has 672 quarters. The five known weeks have 3,360. The full and diagnostic samples reconcile separately. |
| [Coverage and exclusions](../data/validation/fields-v1.csv) | 120 fields have an explicit unit, origin, status, scope, time basis and use. Forty are blocked. The [incident log](../data/validation/incidents-v1.json) records missing evidence and alternatives. |
| [Exposure](benchmarks/validation-exposure-v1.json) | 57 overlapping or distinct episode records. All pre-2027 dates are excluded from new trials. The 2,688 protected DE-LU quarters remain sealed. |
| [New panels](../data/validation/design-v1.json) | Commit `7e85389` registered 24 non-overlapping 2027 weeks before the two capture rounds. Each panel has three weeks per season. No new labels were scored. |
| [Capture checks](benchmarks/validation-captures-v1.json) | On 15 December, the 17:45 and 17:55 UTC slots produced 16 unique HTTP 200 responses. Each round matched 384 native price quarters and 384 forecast load quarters across ES and DE-LU. No curve changed. This measures receipt coverage at two instants. Continuous service and original publication histories are unverified. |
| [Investment example](../data/validation/site-v1.json) | Both designs at two illustrative connections passed interval checks in all three export cases. The three local rebuilds of the private site summary matched exactly. Spain has complete historical price coverage in these windows. The example uses perfect foresight. It establishes no site ranking for a buyer. |

The historical price MAE fell from €73.291 to €71.558/MWh. Spread MAE rose from €19.071 to
€19.516/MWh. Generation and free exchange errors also rose. The joint case still reports
499,031.308 MWh of unserved energy across the five weeks. Those weeks cannot prove forecast
skill. The two Great Belt terminals each retain 336 hourly readings alongside 14,784 native
quarter-hour observations on the other cuts.

**Uncertainty and cost.** No confidence interval for a future candidate is available.
The [protocol](validation-protocol.md) specifies a paired, seasonal block comparison and an
inconclusive result for inadequate evidence. The archived solve totals were 231.57 seconds
for the national control and 321.04 seconds for the joint model. The two rebuilds in the
final scorecard run took 71.17 and 66.33 seconds on this machine. No data purchases were made.

## Verification and next decision

The [scorecard](benchmarks/validation-scorecard-v1.json) and its reader digests are recorded
at `7a575d4`. All 54 focused tests passed. The full suite passed 890 tests in 120.59 seconds.
The offline foundation verifier agreed across all 25 reports. The checks include deliberate changes to clocks, membership, late
inputs, upstream dependencies, revisions, prices, energy and settlement. Historical checks
use local archives. Statistical tests use synthetic losses.

The next hypothesis is that dated offer costs and feasible capacity will reduce high-price
underestimation without degrading spreads or unserved energy. It requires a separate study.
Review all entrants, input rights, dependency manifests, power and access evidence before
the registered lock. Missed deadlines or exposed labels require a new panel. No model or
trading decision is enabled by this record.

The production model was unchanged. To recover the pre-G01 source tree without disturbing
local edits, run `git archive --format=zip --output=outputs/pre-g01-d2b07bc.zip d2b07bc` from
the repository root with a fresh output filename. Retain the separate local data archives.
