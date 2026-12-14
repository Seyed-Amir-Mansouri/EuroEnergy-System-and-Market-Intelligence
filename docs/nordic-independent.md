# Independent Nordic reconstruction

The [comparison design](../data/nordic-independent-2026.json) was frozen in `82802b6` before collecting these observations. It tests the price and physical flow hypotheses developed in [March](nordic-domain.md) and [the Swedish demand comparison](swedish-demand.md). The [July and November comparisons](independent-replay.md) retain their original definitions and results.

All periods start at 00:00 UTC and include the last date shown. Each week has 672 quarter hours. The last Sunday in October contains 100 local quarters in Stockholm. Both occurrences of the repeated hour keep their UTC identities.

| Calibration in 2026 | Evaluation in 2026 | Market constraints | Projectable border quarters | Unavailable |
| --- | --- | ---: | ---: | ---: |
| 17–23 August | 24–30 August | 81,520 | 24,864 | 0 |
| 12–18 October | 19–25 October | 71,092 | 24,324 | 540 |

## Native observations and grid assignments

The [ENTSO-E inventory](benchmarks/nordic-independent-entsoe-2026.json) verifies 76 A44 day-ahead price documents and 32 A31 Italian capacity documents, with 1,344 native quarter hours each. These include the calibration weeks. The importer checks the document and receipt hashes, zone identifiers, units, auction sequence, revisions and every delivery interval. It uses only the preceding week for price calibration.

The [bus audit](benchmarks/nordic-independent-geography-2026.json) checks both periods against the operating replay network. The counts below are identical in both windows. The electrical corrections put Utsjoki in Finland and preserve the two Norwegian terminal assignments. The Messina cut is a zero-injection reporting choice. The separate French SACOI transit bus is outside these country counts. A complete computational mapping leaves the polygon and inferred assignments unconfirmed.

| Country | Buses | Electrical terminal evidence | Polygon candidates | Connectivity inferences | Reporting cuts |
| --- | ---: | ---: | ---: | ---: | ---: |
| Norway | 294 | 2 | 286 | 6 | 0 |
| Sweden | 215 | 0 | 205 | 10 | 0 |
| Denmark | 60 | 0 | 43 | 17 | 0 |
| Italy | 592 | 0 | 583 | 8 | 1 |

Use the [earlier replay prerequisites](independent-replay.md#reproduction) and the original local geographic sources. The first command runs offline. Add `--acquire` for missing ENTSO-E files and set `ENTSOE_API_KEY` locally. Use `--attempts 2` on a later pass to retain and retry transient failures. A new response can have a new identity and cannot replace a pinned snapshot. Build registries and crosswalks into a fresh directory only. The final verification can be repeated independently.

```powershell
$geo = 'data/local/nordic-independent-2026'
$out = 'outputs/data-foundation/nordic-independent-2026'
python -m euroenergy.nordic_panel --output "$out/entsoe-check.json"
python -m scripts.prepare_independent_geography --nordic --output $geo
python -m scripts.prepare_independent_geography --nordic --output $geo --crosswalks
python -m scripts.prepare_independent_geography --nordic --output $geo --verify-assignments "$out/assignments.json"
```

## Market constraints and physical projections

The [JAO audit](benchmarks/nordic-independent-jao-2026.json) checks 252 batches including 31 net position coordinates and 37 border monitors in both directions. Only the nonredundant constraints and border coefficients from the final capacity calculation can enter the simulation and projection. The published positions and flows are for later validation. Their archive checks establish delivery coverage and file integrity. They do not measure market or meter accuracy.

**NO2–NO5.** JAO marks both directions of this border `Out` for 540 quarters from 19 October at 07:00 through 24 October at 21:45 UTC. The [Nordic publication handbook, page 12](https://publicationtool.jao.eu/PublicationHandbook/Nordic_PublicationTool_Handbook_v1.8.1.pdf#page=12) classifies this status as invalid. All 31 shift factors and the corresponding published flows are absent. No physical outage or zero exchange can be inferred. Retain the remaining 132 projections and report the gap alongside the meter coverage. A comparison requiring every border in every quarter remains incomplete.

Recheck the local archives with the last command below. For a fresh acquisition, the loop uses the pinned plan and skips existing captures. Choose a new output file on each audit. New captures can have different retrieval times and checksums.

```powershell
foreach ($window in 'august','october') {
    foreach ($kind in 'domain','monitor','positions','outcome') {
        python -m euroenergy.nordic_archive --acquire --window $window --kind $kind
        if ($LASTEXITCODE -ne 0) { throw "Review $window $kind" }
    }
}
python -m euroenergy.nordic_domain_audit --output outputs/data-foundation/nordic-independent-2026/jao-check.json
```

This study uses historical reconstruction inputs. Original publication and revision times remain unverified. It cannot certify day-ahead forecast accuracy or unlock the [Germany–Luxembourg holdout](pilot-validation.md).
