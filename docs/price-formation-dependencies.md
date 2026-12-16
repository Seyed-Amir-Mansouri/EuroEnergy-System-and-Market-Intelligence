# G02 historical input audit

**Keep the joint model.** The dispatchable capacities and the 27 scored
cross-border limits can be reproduced without using delivery-week observations
of the outputs being scored. The historical models still depend on realized
renewable production, load and fixed schedules. Several of these inputs have
gaps. Removing diagnostic quarters still leaves imputed data in the sample.

The [machine-readable audit](benchmarks/formation-dependencies-v1.json)
records missing dates in UTC, area and fuel counts, source hashes and
settlement checks. It covers March and the five known 2026 weeks only.
The [historical scorecard](price-formation-scorecard.md) remains unchanged.

## Missing generation and demand

The table counts missing quarter-hours of production by country and technology
before splitting countries into zones. A single time can therefore count more
than once. The last two columns cover only Danish solar, onshore wind and
offshore wind. One technology-hour means all four quarters for that technology
were missing. Energinet volumes sum DK1 and DK2 once per native hour.

| Week starting UTC | Interpolated demand, national area-quarters | Interpolated demand, joint area-quarters | Missing generation proxy cells | Whole Danish technology-hours missing | Energinet MWh in those hours |
| --- | ---: | ---: | ---: | ---: | ---: |
| 23 March | 24 | 24 | 367 | 74 | 724.34 |
| 18 May | 16 | 28 | 170 | 31 | 5,124.02 |
| 6 July | 0 | 0 | 132 | 20 | 411.16 |
| 20 July | 0 | 0 | 18 | 1 | 0.52 |
| 24 August | 1 | 1 | 42 | 5 | 5.00 |
| 9 November | 0 | 0 | 0 | 0 | 0.00 |
| **All six weeks** | **41** | **53** | **729** | **131** | **6,265.05** |

- Demand was interpolated in Moldova on 25 March, Greece and Serbia on
  29 March, Denmark and Moldova on 21 May and Estonia on 28 August. Twelve
  Danish quarters affect both DK1 and DK2. In total 37 distinct quarters
  contain interpolated demand, including 35 outside the diagnostic union.
- The legacy replay filled 729 of 389,760 national production proxy cells
  with zero. They span 641 distinct quarters, including 635 outside the
  diagnostic union. Denmark accounts for 634 cells. Of those, 524 cover the
  131 complete technology-hours. The remaining 110 are in partial hours.
- Energinet reported positive energy for every fully missing Danish
  technology-hour. No hourly total was assigned to a partial gap. The
  6,265.05 MWh figure measures the disagreement between sources with
  different coverage. It cannot determine available MW, dispatch, or the
  causal effect on DK2 prices or the DK1 minus DK2 spread. The audit never
  substitutes settlement energy into the controls or the candidate.

## Which inputs can be reconstructed

The [offline checker](../scripts/formation_dependencies.py) verifies the
original comparison, model code, archive manifests, time bounds and regional
receipts. All capacity, demand and exchange comparisons use a tolerance of
0.000001 MW. The candidate shares the joint model's physical inputs exactly.
Its only changes are the five [Norwegian reservoir bids](price-formation-readiness.md).

| Input | Check and remaining limits |
| --- | --- |
| Dispatchable capacity | Rebuilt 1,193 national and 1,687 joint offer profiles using 110% of the preceding seven-day peak, then applying the registered regional allocations. Of the national profiles, 45 used incomplete calibration histories with 11,557 missing quarter-hour cells. Six other incomplete series had no positive calibration peak and produced no offer. These proxies cannot establish plant availability. |
| Realized generation | Rebuilt 580 national and 827 joint profiles. Solar, onshore and offshore wind, run-of-river hydro and marine generation remain outside the non-proxy dispatch score. In November the existing Denmark exception uses ENTSO-E load and hourly Energinet renewables. Its four thermal and biomass series have just 224 of 672 calibration quarters each. |
| Area demand | Checked all 33 national loads and 40 joint area loads directly, including reported Norwegian pumping and Danish and Swedish eSett shares. For Italy only the total across seven areas was checked against national load. Monthly TotalLoad files stayed closed to avoid access outside the allowed dates. Technology allocation uses the 2024 GenerationPlants workbook. |
| Regional production shares | Danish and Swedish thermal, hydro and nuclear allocations use prior energy shares where applicable. Wind and solar use delivery shares. The report retains eSett's inferred zero residuals separately. A reconciled residual still needs review for trial eligibility. |
| Exchange | All 27 scored corridors per week matched the prior absolute trade peaks in both directions. All 26 fixed schedules matched observed trades, with no missing schedule silently replaced by zero. The other 16 national and 39 joint free corridors per week were outside this particular source reconstruction. Their frozen bounds remain part of the [matched replays](price-formation-scorecard.md). |

## Trial implications

The [source rules](../data/validation/source-windows-v1.json) make missing
mandatory comparisons or imputation inconclusive. Keep the denominators and
record both native blanks and any subsequent conversion. A successful solve,
a zero value in an offer table, or removal of diagnostic quarters cannot
establish complete inputs. The next Denmark data check should reconcile
Energy-Charts public_power coverage and Energinet ProductionConsumptionSettlement
categories, units and revision timestamps before proposing a different series.
Any future source change requires prior approval and registration. The current
candidate stays frozen. See the [outstanding evidence](price-formation-readiness.md#outstanding-evidence)
and [source permissions and attribution](price-formation-sources.md).

## Reproduce locally

Use the [G01 environment](validation-protocol.md) and verified historical
archives. Choose a new output filename. The audit makes no network requests.

```powershell
$path = 'outputs/data-foundation/g02/dependencies-repeat.json'
python -B -m scripts.formation_dependencies --output $path
python -B -m pytest -q tests/test_formation_dependencies.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

Two invocations produced the same report, with SHA-256
`96fa5336a59ccad56cf880898c0c1a97143249a5586233c891f1dae515b5a4b5`.
All 168 focused checks and 1,037 full-suite tests passed. The foundation
verifier confirmed agreement across 25 reports. The DE-LU forecast holdout
remains sealed and pilot release remains unverified.
