# French unit generation and grid voltage

The [national comparison](france-nuclear.md) found that the six-month offer ceiling covered reported aggregate French nuclear production in every quarter of 23–29 March 2026 UTC. Comparing the units separately reveals **28.67 GWh of production above the applied unit limits within registered ratings**. Unused capacity at other units can hide these discrepancies in a national total.

The [source and comparison report](benchmarks/march-2026-french-unit-check.json) records the queries, revisions, document timestamps, hashes, signed generation, connection evidence and sensitivity results. A [second calculation](benchmarks/march-2026-french-unit-verification.json) uses decimal arithmetic and the archived CSVs. Both checks use all 38,304 unit-quarters. The observations enter validation only. The comparison leaves market clearing, price validation rules and assignments unchanged.

## Identity and time

The [ENTSO-E Transparency Platform](https://www.entsoe.eu/data/transparency-platform/) supplied two French A95/B11 configuration extracts dated 23 and 30 March 2026. Each contains 181 versions. Excluding seven future versions leaves 174 facilities and 241 listed units. Among all technologies, 35 facilities lack a unit list and 13 have different parent and unit capacities. Those records cannot supply a reconciled unit limit.

All 57 nuclear units reconcile to their production resources. Their identifiers, voltages and capacities agree with the [French register comparison](rte-connections.md). They total 62,990 MW across 18 site codes. The [four-country registry](physical-assignments.md#four-country-registry) supplies seven candidate buses for 24 units totaling 25,340 MW. The candidates account for 38.69% of signed nuclear output. A95 voltage agreement provides a second check on the voltage field. It does not confirm the reduced-network bus.

Eight A73/A16/B14 documents cover the local delivery days of 23–30 March in Europe/Paris. They span 22 March 23:00 through 30 March 22:00 UTC exclusive. The clock-change day contains 92 quarters. The final document supplies the last eight quarters of the requested UTC week. For each W-EIC and resource pair the reader requires exactly one reported direction per quarter. Variable blocks stop at the end of their published period. A change of direction within a day can produce two series for one unit.

| Reported direction | Unit-quarters | Energy (GWh) |
| --- | ---: | ---: |
| Injection | 31,852 | 7,376.313 |
| Withdrawal | 6,452 | 23.862 |
| Signed total | 38,304 | 7,352.451 |

The signed total subtracts reported withdrawals. The documents do not establish that the rating and generation series share a gross or net basis. Eighteen units report generation above the listed rating in 4,696 unit-quarters, totaling 15.632 GWh above rating. Preserve those values. Changing the ratings to fit the observations would invalidate the comparison.

## What the notices explain

Use the [previously verified outage experiments](france-nuclear.md#reproduce). Each archived unit table is sparse. A missing notice cell uses that unit's original registered rating in the offer. An explicit zero remains zero. The audit checks the number of applicable notices and reproduces all 672 aggregate limits before comparing production.

| Existing market case | Nuclear dispatch MAE vs signed output (MW) | Mean bias (MW) | Within-rating excess above unit limits (GWh) | Reported generation at a zero limit (GWh) |
| --- | ---: | ---: | ---: | ---: |
| Constant offer | 8,332.10 | +8,332.10 | No unit ceiling | No unit ceiling |
| March archive alone | 2,970.38 | −2,107.09 | 955.757 | 942.452 |
| Six archives, prior-day cutoffs | 3,603.41 | +3,603.41 | 28.674 | 15.190 |
| Final revisions, hindsight | 2,841.08 | +2,839.89 | 3.243 | 0.701 |

Within-rating excess equals the positive part of the smaller of production and registered MW minus the applicable limit, integrated in quarter-hours. Add the separate 15.632 GWh above nameplate to recover all production above modeled unit limits. The zero-limit column is a separate diagnostic and overlaps the other quantities.

The prior-day case still has 1,154 unit-quarters with positive output against a zero limit. Of these, 183 exceed 10 MW and account for 14.966 GWh. In hindsight, eight such readings exceed 10 MW, totaling 0.477 GWh. The 10 MW split describes the magnitude of the discrepancies. No reading is dropped from scoring. Later revisions cannot be used to improve a historical day-ahead forecast.

## Voltage sensitivity

The [incident rating screen](physical-assignments.md#four-country-registry) identified one location where the sum of assigned capacities exceeds modeled line ratings if transformer paths are omitted. At Tricastin the four 915 MW units share a 225 kV candidate bus. Both registers report 225 kV. The other incident branches sum to 2,513.64 MW. Peak signed reported production is 2,725.87 MW. Signed output exceeds that line-only sum in 637 quarters by 29.77 GWh in total.

A separate linear power-flow calculation injects 1 MW at the 225 kV candidate and withdraws 1 MW on the adjacent 400 kV bus. It holds converter schedules fixed, starts with zero other flows and solves the passive AC response. The first branch to reach its rating sets the transfer bound for this specific injection pair.

| Model sensitivity | Share through transformer | Transfer bound (MW) | Quarters above bound if the full site output moved between levels |
| --- | ---: | ---: | ---: |
| Original grid | 93.39% | 15,312.23 | 0 |
| Transformer path omitted | 0% | 1,533.32 | 672 |

The modeled transformer rating is 14,300 MW. No operator rating, historical topology or measured transformer loading has been established here. The sensitivity assumes the full positive site position moves to the higher voltage. Real load and other flows can change the result. Retain the existing network and the candidate status.

## Reproduction

Use the [March grid registry](physical-assignments.md#rebuild-the-registry), [French municipal links](french-spatial.md#reproduce) and both [outage runs](france-nuclear.md#reproduce). The raw archives remain local under provider terms. To acquire a separate source snapshot, set `ENTSOE_API_KEY` in the environment and run `python -m euroenergy.french_unit_sources --output data/raw/entsoe/fr-march-unit-check/new-capture`. The offline reader pins the original capture and rejects different receipts. Original publication times and complete revision histories remain unverified.

Use new destinations. The commands below use the original two upstream builds. Update their paths for other reproductions.

```powershell
$base = 'outputs/data-foundation'
$work = "$base/fr-unit-repeat"
$links = "$base/generation-assets"
$outages = "$base/france-nuclear-2026"
python -m euroenergy.french_unit_check --registry "$base/physical-registry-march-01" --candidates "$links/fr-regional-02/links/candidate-buses.csv" --outages "$outages/first" --output "$work/first"
python -m euroenergy.french_unit_check --registry "$base/physical-registry-march-02" --candidates "$links/fr-regional-03/links/candidate-buses.csv" --outages "$outages/second" --output "$work/second"
python -m euroenergy.french_unit_verify --first "$work/first" --second "$work/second" --outages "$outages/first" --output "$work/decimal-a.json"
python -m euroenergy.french_unit_verify --first "$work/first" --second "$work/second" --outages "$outages/second" --output "$work/decimal-b.json"
python -m pytest -q tests/test_french_unit_check.py tests/test_zone_configuration.py
```

All three unit CSVs and the report were byte-identical across builds. Both decimal checks also produced identical output.
