# European electricity data foundation

Assessment as of 14 December 2026. Historical comparisons are reproducible for the listed periods. The data foundation remains under development. The [pilot release criteria](pilot-validation.md) are separate and unchanged.

## What can be used

| Use | Verified evidence | Limitation |
| --- | --- | --- |
| Regional price and dispatch studies | The [audited March comparison](european-price-evidence.md) clears 47 areas, including NO1–NO5, SE1–SE4, DK1–DK2 and seven Italian areas. The [coverage report](benchmarks/march-2026-verified-coverage.json) classifies 38 of 50 catalogued price areas as supported, six as approximated and six as unsupported. | These counts describe the price comparison. They do not measure grid or asset coverage. Realized production and retrospective schedules enter the replay. |
| Independent historical comparison | The [July and November studies](independent-replay.md) use the same price, spread and commercial exchange panel for three prespecified configurations. They also compare twelve metered boundaries. | The 47-area configuration improved price error but increased spread error in both weeks relative to the national control. November also contains unserved demand and artificial absorption. |
| Nordic network and reservoir sensitivity | The [March flow-based experiment](nordic-domain.md) independently reproduced 45 solution file hashes over nine configurations. It checks 79,228 published constraints, 7,836 quarter-hour meter values and 168 hours at both ends of Great Belt. | The best price and meter configurations differ. None of the revised configurations has independent-period performance evidence. Published expected flows and meters are kept separate. |
| Controlled price drivers | [Fourteen cases](benchmarks/replay-compatibility-2026.json) reproduced 310,464 price cells on the original market representation. | These are controlled sensitivities. The comparison does not establish causal attribution of historical prices or validate the revised Nordic offers. |
| Historical and planning geography | The [registry and audit](planning-bridge.md) connect 18 historical zones to six dated networks. All 43 reference routes were reconciled and the original March dispatch reproduced. | The mapping is inferred from network topology. Historical EICs have dated evidence. Planning labels cannot establish future market boundaries or injection buses. |
| Continuous long-term simulation | [Physical archive checks](independent-replay.md) and [directional limit checks](planning-bridge.md) covered 844,224 quarters through 2050. A matched storage horizon reproduced all 18 opening arrays. | The archive still has 69.56 TWh of unserved demand, including 44.35 TWh in SE01 and 9.53 TWh in NOS3. Calibration of the full scenario remains open. |
| Norwegian reservoir sensitivity | The [NO5 comparisons](norwegian-reserve-geography.md) reproduce 20,352 scored control quarters across four earlier commitment windows. The extended February–March 2043 comparison reduced total unserved energy by 10.75 GWh. | The same trial increased March shortfalls outside NOS3 by 42.42 GWh. The measured area series is a proxy for the modelled reservoir. The reserve policy remains experimental. |
| Germany–Luxembourg day-ahead forecast | [Input preflight](benchmarks/de-lu-input-readiness-2026-12-14.json), [synthetic rehearsal](benchmarks/de-lu-synthetic-rehearsal.json) and [prospective capture](benchmarks/de-lu-prospective-2026-12-15.json) provide separate checks. | Preflight failed. The 13 April–10 May 2026 holdout remains sealed. There is no eligible forecast error or persistence comparison. |

The March price exceptions are CH, IE(SEM), ME, MK, RS and XK (approximated), plus AL, CY, IT-SACOAC, IT-SACODC, NO2NSL and UA-IPS (unsupported). The independent weeks used a narrower, prespecified catalog. A missing comparison need not mean that a market publishes no data.

## Physical assignment evidence

The denominators differ by source. A registry connection or a match on coordinates alone cannot identify the correct model bus, transformer side or voltage for a specific historical date.

| Scope | Evidence and coverage | Remaining uncertainty |
| --- | --- | --- |
| [France](data-sources.md#french-generation-storage-and-electrical-site-identifiers) | 838 of 848 direct RTE records in the September snapshot matched published site codes, covering 104.13 of 105.16 GW. | 58 comparable voltage records disagreed. Historical EIC changes and model bus identity still need verification. |
| [Germany](data-sources.md#german-generation-units-and-candidate-transmission-sites) | 99 of 116 screened units linked to the extra-high-voltage register, covering 29.41 of 30.56 GW. Six units have separate evidence for the 380 kV grid boundary. | The screened set is a subset of German generation. Geographic candidates and grid-boundary buses must remain distinct. |
| [Norwegian hydropower](norwegian-spatial.md) | Of 1,787 positive-capacity plants totalling 33,910.58 MW, one has a confirmed named station, 1,752 have unique registry matches and 34 remain ambiguous, absent or later. | A confirmed station does not resolve injection voltage. The site allocation keeps 14,795.95 MW on uniform weights. |
| [Norwegian demand](norwegian-spatial.md) | The capped municipal proxy allocated 2,777.143 of 2,881.257 GWh of served load. Combined with hydro allocation it reduced NO5–NO2 cut MAE from 453.87 to 410.80 MW. | The remainder uses equal site weights. Rerouting and industrial demand remain material. This regional power-flow experiment uses a different solver and input basis from the Nordic border projection. |

There is no defensible European percentage of operator-confirmed injection buses in these samples. Preserve the country-specific denominators and evidence classes until a common asset, connection, substation, bus and planning-area inventory exists.

## Outstanding work

1. **Shared effective dates and provenance.** Extend the verified March and planning correspondence to other dates and regions only where supported. Trace the demand, generation and storage inputs behind each model node to their asset populations and dates. The current [source register](data-sources.md), replay manifests, scenario inputs and forecast receipts use separate conventions. Complete the cross-source inventory of units, licensing, native cadence, availability, revision history and observation type, including weather, outages, fuel, carbon and storage.
2. **Physical and commercial consistency.** Test the retained Nordic alternatives on a new period frozen before accessing outcomes. Preserve both older independent results. Resolve directional converter limits, losses and ramping before assuming that improved zonal prices imply improved physical flows. Compare actual terminal assignments and transformer ratings against the remaining discrepancies.
3. **Forecast eligibility.** Obtain operator-confirmed auction closure evidence for 1 January–10 May 2026 delivery and original price publication and revision records for 25 December 2025–10 May 2026 delivery. The prospective archive cannot establish missing historical timestamps. Require every existing preflight check before scoring all 2,688 holdout quarters against €25/MWh and both persistence benchmarks.
4. **Scenario readiness.** Reconcile remaining unserved demand with the dated generation, storage, network and demand assumptions before describing long-term prices or adequacy as calibrated. Reproduce the full chronology with any changed geography and retain the current archive as the control.

The individual study guides contain commands and the machine-readable reports contain the comparison panels and source digests. Source snapshots with reuse restrictions remain local.
