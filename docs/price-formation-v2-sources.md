# G02 v2 historical inputs and exclusions

**18 December 2026.** The [registration](../data/validation/formation-development-v2.json)
permits only local historical comparisons. Nine of the 13 configurations have
inputs for all six replays. The original [control and gap audit](price-formation-v2.md)
covers the excluded demand and generation repairs. Two coal cases also lack
required observations. A diagnostic result cannot become a nominee.

## Dates and access

All dates in the table are in 2026 and inclusive. Each replay and each
preceding calibration runs for seven days starting at 00:00 UTC. Fuel days
run from 06:00 to 06:00 in Europe/Berlin. The last Sunday gas day overlaps
the replay and is excluded. No hourly or monthly fuel series substitutes for
a missing daily input.

| Replay | Calibration | THE gas and T3PA dates | T3PA events | Missing paired API 2 and ECB dates |
| --- | --- | --- | ---: | --- |
| 18–24 May | 11–17 May | 11–16 May | 3 | 11–15 May |
| 6–12 July | 29 June–5 July | 29 June–4 July | 4 | 29 June–3 July |
| 20–26 July | 13–19 July | 13–18 July | 4 | 13–17 July |
| 24–30 August | 17–23 August | 17–22 August | 5 | 17–21 August |
| 9–15 November | 2–8 November | 2–7 November | 4 | 2–6 November |
| 23–29 March, diagnostic | 16–22 March | 16–21 March | 5 | 16–20 March |

### Historical controls and labels

The six comparison and source-manifest hashes in the [input lock](benchmarks/formation-freeze-v2.json)
bind the original versions. For each row above, the base-source and zonal
price records span exactly the two weeks from calibration through replay.
The historical NO, SE, DK and IT registry dates match all six intervals.
Only the first week supplies prior peaks, persistent output quantiles and
local reservoir medians. Realized demand, proxy production, regional
allocation and fixed trades are retrospective inputs. Dispatch measurements
remain separate from the offer changes.

| Archive | Timing and access disposition |
| --- | --- |
| Energy-Charts public_power and cbet | The local unit and request checks admit the historical series for internal comparison. The timestamps on disk do not establish original publication. Across each two-week window the archive recorded HTTP 400 for Albania's production and exchanges and HTTP 404 for Ukraine's production. The historical matched panel remains fixed. No invented measurements or replacement zones enter it. |
| Energy-Charts prices in the March base inventory | For 16–29 March the archive recorded HTTP 400 for AL, BA, GB, MD, MK and XK and HTTP 429 for GR and IT-Sicily. Of 41 successful receipts, 26 were marked private and internal and 15 carried CC BY 4.0. The comparison uses the separate pinned ENTSO-E panel. |
| ENTSO-E A44 day-ahead prices, directional capacity, and Nordic zonal inputs | All six price panels report unverified first publication and incomplete revision history. Preserve the frozen auction choices, pre-week Nordic input slices and the distinct delivery labels. No redistribution clearance was established. |
| NESO demand and Elexon FUELHH | Use historical demand and the last archived publication per half-hour fuel observation. Keep negative net production out of gross-output labels. Retrospective corrections and first-release evidence remain unresolved. |
| eSett, Energinet and Terna | Use only the historical demand shares, reported pumping and allocation records in the frozen tables. Preserve the November Danish exception. No self-consumption adjustment, unverified revision substitution or reopening of monthly load files. Original vintages and expanded permissions remain unverified. |
| Network and dispatch tables | Five grid receipts per window were marked ODbL 1.0 in the archive. Keep the 33-area and 47-area LP tables, 26 fixed schedules and 27 scored commercial borders on their historical masks. Grid ratings and bilateral commercial schedules cannot establish actual physical flows. |

The base inventories flag 69 available records per period for provider
terms review. No rights to circulate private source files or to use
unverified streams for a commercial evaluation are assumed. The
[historical exposure rules](validation-protocol.md) continue to apply.

**Gas and carbon.** The [original cost review](price-formation-inputs.md)
records the source terms, gas-day cutoffs and dates without auctions. G02 v2
rechecked all 36 THE daily VTP index observations against six exact XML receipts.
For the 25 successful EEX T3PA allowance auctions it read only the prior
filtered extract pinned by the registration. The annual price workbook stayed
closed. Receipt times postdate the study periods and no original release and
revision sequence has been verified. Reuse is confined to the existing internal
diagnostic scope. Quotes, derived bids and parity values remain private.

**Coal and FX.** [Argus describes the API 2 daily assessment](https://www.argusmedia.com/en/methodology/key-commodity-prices/argus-mccloskeys-api-2)
in its joint coal report and data feed. The public product description provides
no verified daily history for the 30 required weekdays. The local archive
has no admitted licensed series. No subscription was purchased. The matching
[ECB daily USD per EUR series](https://data.ecb.europa.eu/data/datasets/EXR/EXR.D.USD.EUR.SP00.A)
was identified. No exchange-rate observation was required in isolation because
the coal leg was absent. The table records missing pairs without implying that
the ECB failed to publish. Exclude both coal and gas-plus-coal solves.
Do not replace an assessment with a futures settlement or a scenario input.

**Capacity.** The [ENTSO-E unit description](https://transparencyplatform.zendesk.com/hc/en-us/articles/16967421232020-Production-and-Generation-Units)
and [unavailability product](https://transparencyplatform.zendesk.com/hc/en-us/articles/16652173943828-Planned-Unavailability-Changes-in-Actual-Availability-of-Generation-Production-Units-15-1-A-15-1-B-15-1-C-15-1-D)
describe distinct inputs. The local ProductionAndGenerationUnits_r3.1 register,
outage revisions and offer mappings are insufficient to establish unit availability
across the six calibration and replay pairs above. The existing
[March audit](zone-outage-audit.md) records identity mismatches and superseded
notices. The local monthly outage ZIP inventory ends in May. No mixed-period
archive was opened. Do not equate nameplate capacity or missing notices with
available generation.

## Isolated changes

**Thermal costs.** Use the [TYNDP common technology reference](https://2026.entsos-tyndp-scenarios.eu/download/)
and the [dated input reader](../scripts/formation_v2_cases.py). All heat rates
use net calorific value. Divide the mean gas price on its assumed gross
basis by 0.9. Multiply the volume-weighted allowance price in €/t by the
combustion factor in kg/GJ and 0.0036 to obtain €/MWh thermal. Divide the
sum of fuel and carbon costs by efficiency and add variable operating cost.
The calculations use unadjusted reference operating costs and assume the
same gas index for the original EU and Norway offer scope.

| Reference | Net efficiency | Net GJ per MWh electric | kg CO₂ per net GJ | Variable €/MWh electric |
| --- | ---: | ---: | ---: | ---: |
| CCGT present 1 | 56% | 6.429 | 57 | 1.60 |
| CCGT old 2 | 48% | 7.500 | 57 | 1.60 |
| Hard coal old 2 | 40% | 9.000 | 94 | 3.30 |

The gas case reproduces the original gas_single offer hashes for each week.
One contrast removes only the allowance cost. The other changes only efficiency.
For coal, solve the same equation backwards at the gas bid, subtracting
coal operating costs before multiplying by 0.40 and then subtracting coal
carbon cost. Multiplication by 6.978 converts €/MWh thermal to €/t under
the registered heat-content assumption. The private output is a break-even
threshold. No actual coal assessment enters the LP.

**Availability.** Reconstruct each gas and hard coal offer from the preceding
seven-day peak, including Norwegian zonal production and national totals before
regional allocation. The diagnostic removes the 10% margin on verified
offers. Incomplete histories on offered profiles include Danish hard coal
in March (238 missing quarters), Moldovan gas in the 6 July case (316),
and Danish gas (448), Spanish gas and hard coal (one each), and Italian hard
coal (481) in November. The historical peak is the maximum of available
observations. The comparison cannot identify actual plant outages.

**Low bids, water and transfers.** Use only the historical, hash-checked
generation archive and its preceding-week slices for the low tranche.
Retain existing bids for incomplete observations. Danish waste and Spanish
nuclear and waste are skipped in November. The Norwegian reservoir case
reproduces the prior five local price medians and original B12 inputs.
Test only the westbound Great Belt limit at 600 MW instead of 180 MW, holding
the eastbound direction at 180 MW. This tests a nominal envelope without
claiming a published transfer capability. Preserve fixed schedules, the
joint wind and solar capture profiles and all registered scoring masks.

The [source and timing audit](price-formation-sources.md) and
[historical dispatch review](price-formation-dispatch.md) govern auction
sequences, native labels, access and revision limitations. No expanded
rights, fresh comparison, forecast eligibility or production change follows
from this study.
