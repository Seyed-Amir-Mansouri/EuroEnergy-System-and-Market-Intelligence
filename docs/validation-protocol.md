# EuroEnergy validation protocol v1

The [decision record](validation-decision.md) separates reproducibility from product acceptance.
Use the [machine-readable scorecard](benchmarks/validation-scorecard-v1.json) with the
[field inventory](../data/validation/fields-v1.csv), [access and incident log](../data/validation/incidents-v1.json)
and [frozen study design](../data/validation/design-v1.json).

## Reproduce the checks

Use the repository root and the original local archives. This run used Windows x64, Python 3.11.9,
NumPy 2.3.4, pandas 2.3.3, SciPy 1.17.1, requests 2.34.2, tzdata 2025.2 and openpyxl 3.1.5.
The local test environment also supplies highspy 1.16.1, pypdf 7.4.0, Shapely 2.2.0, pyproj 3.7.2,
pyshp 2.3.1 and pytest 9.2.0. These paths point to the dependencies already installed for this checkout.

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'outputs/data-foundation/italian-geo-dependencies') + ';' + (Join-Path (Get-Location) 'outputs/data-foundation/solver-test-dependencies') + ';' + (Join-Path (Get-Location) 'outputs/pilot/local-test-dependencies')
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -m scripts.validation_scorecard --output outputs/data-foundation/g01/repeat-03
python -m pytest -q tests/test_validation_baseline.py tests/test_validation_archive.py tests/test_validation_controls.py tests/test_validation_site.py tests/test_validation_scorecard.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

Choose a new private destination for each repeat. A successful run writes `scorecard.json`,
`environment.json`, two market and dispatch rebuilds under `historical`, and three illustrative
comparisons under `private-site`. Compare the scorecard with the saved version after normalizing
line endings. The offline unit tests can validate the checked-in evidence without a data key.
They cannot replace a rebuild from the local sources. Never commit private site exports,
raw response files, tokens or local price tables.

The full command uses the following local records.

- [Six replay windows](validation-baseline.md) under `outputs/data-foundation`, source manifests
  and meter archives under `data`. The two independent readers rebuild scores from original
  solved exports and captured observations. The command does not rerun market clearing.
- The [registered archive](../data/validation/capture-v1.json) under
  `data/raw/prospective/validation-v1`. Receipt hashes, document revisions, exclusions, dates
  and native clocks are recorded in the [two-cycle audit](benchmarks/validation-captures-v1.json).
- The three pre-existing site profile CSVs and summary files under `outputs/site-comparison`.
  [Case assumptions and hashes](../data/validation/site-v1.json) freeze these inputs.
  The accepted price export is from the March joint run. Reconcile margins against the older
  illustration within €0.01 and power, energy and capture price within 0.00001 in their own units.
  The private output also records interval energy, grid limits, sales, fees, storage losses,
  wear and incremental weekly margin for each case.

## Which evidence can be used

The [exposure inventory](benchmarks/validation-exposure-v1.json) joins the dated study plans,
the Swiss development and incomplete periods, the earlier DE-LU fits and model selection,
the six known replays, the two physical meter weeks and prospective commissioning.
Multiple records can refer to the same period. Partial, transferred and unscored work remains
excluded. The broader exclusion of all pre-2027 dates covers unknown access and studies
without sufficient provenance. The planning trajectory to 2050 is a simulation. It provides
no observations for accuracy claims.

A previous [pilot preflight](pilot-validation.md) checked SMARD coverage across the protected
dates. The later input-only preflight still has no verified closure calendar. Keep
[12 April 22:00 UTC, 10 May 22:00 UTC) 2026 sealed for every geography, including upstream
calibration, neighboring aggregates and feature dependencies. Only the separate approved
forecast procedure may revisit that evidence. No score was read or computed for it in G01.

The [24 weeks](../data/validation/design-v1.json) begin on the first and third Mondays of each
month of 2027 at 00:00 UTC. Each contains 672 consecutive quarter-hours. Alternating the
order each month assigns 12 weeks each to the component and integrated panels. Each panel
has three winter, spring, summer and autumn weeks. Dates are half-open. January, February
and December form winter. A minimum seven-day gap separates any two sampled weeks.

| Panel | Weeks | Quarters | Zone prices | Spreads | Free exchanges |
| --- | ---: | ---: | ---: | ---: | ---: |
| Shared component evaluation | 12 | 8,064 | 306,432 | 137,088 | 217,728 |
| Integrated evaluation | 12 | 8,064 | 306,432 | 137,088 | 217,728 |

These are planned denominators. Every trial label and revealing proxy remains off limits here.
The national and joint controls are tied to `d2b07bc` and the archived inputs. Future entrants
have no approval. Before 1 January 2027 UTC, bind the controls, selected component bundle and
integrated candidate to the same protocol and to digests of the source tree, configuration,
weights, training history, source versions, environment, evaluation code and access log.
Use SHA-256 for file and tree manifests. A model without fitted weights still needs a hashed
declaration. Verify the referenced artifacts and permissions independently.
The metadata checks in `scripts.validation_controls` cannot certify a user's historical access
or authenticate an external supplier. Missing proof prevents evaluation.

Use at most three justified alternatives per module. Compare only on development evidence
using the registered selection rule. A single locked version gets one evaluation.
Freeze all competitors before revealing even the first shared outcome. Unavailable, late,
replaced or subsequently tuned entrants require a new calendar. Never recycle a shared week
for another module after viewing the results. Separate training histories from each panel.
The controls reject reserved dates in development records, including declared upstream parents.

## Clock and source handling

The [source schedule](../data/validation/source-windows-v1.json) defines the next study's
collection times, revision policy and failure rules. They are internal deadlines.
The ENTSO-E Transparency Platform describes updates to [energy prices](https://transparencyplatform.zendesk.com/hc/en-us/articles/16647234190100-Energy-Prices-12-1-D)
and [load forecasts](https://transparencyplatform.zendesk.com/hc/en-us/articles/16647979768084-Actual-Total-Load-Day-ahead-Per-Bidding-Zone-6-1-A-6-1-B).
The response's creation time supplies no proof of the first release or forecast issue.
Check [source terms](https://www.entsoe.eu/data/transparency-platform/) and primary-owner
permissions before any expanded use. The local archive supports receipt verification only.

For the commissioning test, each of two UTC slots requested ES and DE-LU prices and
day-ahead load forecasts for delivery on 15 and 16 December 2026. A44 uses the unnumbered
Spanish day-ahead series and DE-LU sequence 1. A65 requires process A01. Decode variable
blocks only within their declared period. Reject gaps in fixed blocks and duplicate positions.
Audit the exact zone, product, clock, unit and raw hashes. Count each repeated delivery cell
once. Keep the two response histories even when values agree.

```powershell
python -m scripts.audit_validation_archive --output outputs/data-foundation/g01/capture-recheck.json
python -m scripts.register_validation --output outputs/data-foundation/g01/exposure-recheck.json
```

The optional collection command `python -m euroenergy.validation_archive --slot 09:00` uses an
authorized `ENTSOE_API_KEY` during that actual UTC slot. From 16 through 30 December 2026,
09:00 covers next-day load only. The 12:30 and 17:45 slots cover both next-day products.
The reader limits those slots to 15 minutes. There is no background scheduler. It cannot
backfill a missed observation or collect a 2027 evaluation day. The commissioning audit
explicitly targets the two registered 15 December cycles. An HTTP failure leaves a local
receipt. Preserve the failed folder, record any new incident separately and register a
new study before changing an acceptance window.

For decision-time evidence, separately prove the forecast issue and auction close. Apply
the earlier of the recorded decision and closure minus one hour. All required publication,
revision, receipt and availability timestamps must precede or equal that cutoff. Missing
metadata, unknown sources, late observations and mixed native clocks fail the check.
Use only reviewed, exact source versions. Validate the entire derived lineage. A revised
label after the outcome deadline goes in a later ledger without changing the registered score.

## Statistical decision

Report the same full, paired timestamps and geographic cells for both controls and the
candidate. Keep unserved and artificial energy visible. The common clean subset is a diagnostic
sensitivity only. Preserve terminal orientation, hourly meter counts, coverage and gaps.
Historical reconstruction permits realized proxies where declared. A forecast may never
use that permission. The [registered rule](../data/validation/design-v1.json) fixes the price,
spread, dispatch, regional and physical-flow criteria. These remain engineering proposals
until approved before outcome access.

Average paired losses within weeks and then equally across weeks within each season.
Weight the four seasonal means equally. Compute relative error reduction as the difference
between control and candidate means divided by the control mean. Resample whole matched
weeks within season, keeping all regions and model versions together. Use 20,000 draws,
seed 20261215 and a two-sided 95% percentile interval with linear quantiles. The effect
threshold and a strictly positive lower endpoint are both necessary. A near-zero baseline
at or below 1e-8 requires absolute reporting. Withhold relative claims.

Twelve blocks per panel are a minimum design, with no power guarantee. Check dependence
and power on development data before the lock. Where the required effect cannot be resolved,
pre-register another full seasonal cycle with the same rule and new dates before revealing any
outcomes. Dependence found after opening a trial makes that comparison inconclusive. Keep
the incumbent. For annual claims use complete 12-month windows rolling monthly through
2028–29, with overlap treated as sensitivity. An investment decision additionally requires
a withheld operating year, documented buyer tolerances and independently verified cash flows.
