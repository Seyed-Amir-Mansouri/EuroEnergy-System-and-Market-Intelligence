# G02 historical cost inputs

This supplement to the [dispatch audit](price-formation-diagnostics.md) describes the
dated inputs available for local reconstruction. It contains no market quotes.
The historical files establish neither forecast eligibility nor permission for
commercial use. No cost inputs have been promoted into the engine.

## Scope and reproducibility

Use the [G01 environment](validation-protocol.md) and a new private destination.

```powershell
python -B -m scripts.formation_commodities --output outputs/data-foundation/g02/commodities-repeat.json
python -B -m pytest -q tests/test_formation_commodities.py
```

Two builds from the local snapshots produced SHA-256
`1031e56d76bd94b56ad79c3bcd7c6539bb223127bf4a9cdff5f430a0cab5449d`.
The [reader](../scripts/formation_commodities.py) pins each receipt. It restricts the
German gas index and the date selector for EU auctions to the six prior windows
before parsing prices. Only gas days wholly contained in the seven-day calibration
week are included. A Sunday gas day ends after the Monday replay begins.

| Replay starting in 2026 | Allowed input dates inclusive | THE gas days | EEX T3PA events | Dates with no event |
| --- | --- | ---: | ---: | --- |
| 23 March | 16–21 March | 6 | 5 | 21 March |
| 18 May | 11–16 May | 6 | 3 | 14–16 May |
| 6 July | 29 June–4 July | 6 | 4 | 1 and 4 July |
| 20 July | 13–18 July | 6 | 4 | 15 and 18 July |
| 24 August | 17–22 August | 6 | 5 | 22 August |
| 9 November | 2–7 November | 6 | 4 | 4 and 7 November |

**Gas.** Six requests for the exact date pairs above succeeded on 15 December 2026.
The [THE DataExport API](https://api.tradinghub.eu/api/dataexport/manual/en)
returned a final PricesEnergyImbalance XML file for each. The VTP daily average
is measured in €/MWh from 06:00 to 06:00 Europe/Berlin. The archive has all
36 expected values and no original release clock. The local receipts are later
than every decision date. The German index would be a regional price proxy for
another hub. It cannot verify plant fuel procurement or a day-ahead price.
The [THE notice](https://tradinghub.eu/en-gb/Home/Disclaimer) requires care over
reproduction. Keep captures private and obtain evidence of permitted use before expansion.

**Carbon.** The original [EEX primary auction workbook](https://public.eex-group.com/eex/eua-auction-report/emission-spot-primary-market-auction-report-2026-data.xlsx)
is pinned to the existing local snapshot. Matching the date field before decoding
quote cells isolates 25 successful T3PA auctions within the permitted dates.
The reader checks the underlying contract, status, volume and bid range.
An absent event remains absent. Auction dates are event dates without an explicit
timestamp zone, receipt at the original decision or proven revision history.
The [EEX disclaimer](https://www.eex.com/en/disclaimer) restricts commercial use.
No commercial license or right to redistribute these prices is established here.

**Efficiency.** The [TYNDP common technology workbook](https://2026.entsos-tyndp-scenarios.eu/download/)
gives standard net calorific value efficiencies of 56% for CCGT present 1,
48% for CCGT old 2 and 42% for OCGT new, with a fossil gas combustion
factor of 57 kg CO₂ per net GJ. These are engineering references.
They do not determine historical plant efficiency, market shares or dated
operating expenses. A gross-basis gas quote needs conversion before applying
a net-basis efficiency. [Eurostat's SHARES manual](https://ec.europa.eu/eurostat/documents/d/energy/shares-manual#page=8)
uses a net-to-gross energy ratio of 0.9 for natural gas. Any use of that ratio
for the THE quote must explicitly identify the assumed quote basis.

## Admission decision

The acquisition and consistency checks pass for local historical input inspection.
All 36 gas days and 25 auctions remain excluded from forecasts and the fresh
comparison. Missing publication and revision evidence, unconfirmed commercial
rights and the absence of a registered commodity intake schedule prevent admission.
The [frozen source schedule](../data/validation/source-windows-v1.json) remains
unchanged. An eligible future comparison needs approved source versions and
clock rules before the lock. Other hypotheses can use the registered historical
offer and transfer tables without this dependency.
