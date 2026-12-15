# G02 source timing and access review

**Keep the joint incumbent. Trial access is closed.** This 16 December 2026 review
uses only historical metadata, public provider documentation and calendar arithmetic.
It changes no [registered rules](validation-protocol.md), entrant, source or
[historical decision](price-formation-decision.md). The [readiness review](price-formation-readiness.md)
lists the 12 exact UTC component weeks, preceding periods and evidence deadlines.
The integrated weeks and DE-LU forecast holdout stay sealed.

Before the 1 January 2027 00:00 UTC lock, the most urgent decisions are whether
separate Nordic input vintages are eligible, whether a later NESO snapshot can
be registered, and how to isolate Italian deliveries upstream. They affect the
controls as well as the nominee. The buyer and owner approvals, power check and
four entrant locks remain necessary. If a lock is missed or results have been
seen, register new dates. The frozen candidate remains unchanged.

## Delivery windows and auction selection

The [historical check](benchmarks/formation-sources-v1.json) verifies the archived
request, zone or directional EIC pair, plan, successful receipt and XML digest
against each pinned joint summary. It checks every period boundary, including those
on rejected sequences, without computing prices or quantities. The scope covers the
five known development replays. March used a different price archive.

| Requested UTC dates in 2026, inclusive of calibration | Before request, quarters per document | After request | Selected daily periods per document |
| --- | ---: | ---: | ---: |
| 11–24 May | 8 | 88 | 15 |
| 29 June–12 July | 8 | 88 | 15 |
| 13–26 July | 8 | 88 | 15 |
| 17–30 August | 8 | 88 | 15 |
| 2–15 November | 4 | 92 | 15 |

All 190 A44 price responses and 80 directional A31 capacity responses covered whole
Brussels delivery days. The source returned an extra 25,920 instrument quarters across
270 documents. Six verified receipts were second captures. The first envelope began
at 22:00 UTC on 10 May, exactly at the exclusive end of the sealed interval.
These counts include repeated deliveries across documents. Every historical selection
used 1,344 quarters per instrument. Those two-week documents combine calibration and
evaluation. Do not copy that practice into a prospective trial.

The selected A44 contract was A01, sequence 1 for AT and DE-LU and unnumbered
elsewhere. The five archives also contained A01 sequence 2 in AT, DE-LU, DK1 and
DK2 and Spanish A07 sequences 1–3. The controls excluded all of them.
[ENTSO-E's contract codes](https://eepublicdownloads.entsoe.eu/clean-documents/EDI/Library/Core/entso-e-code-list-v36r0.pdf#page=24)
distinguish daily and intraday products. A matching duration or currency alone
does not identify the auction. The archive verifies the historical convention.
Operator agreement, original publication and full revision histories remain unverified.

## Prospective exposure

ENTSO-E's [response specification](https://transparencyplatform.zendesk.com/hc/en-us/articles/15727773247124-Query-Response)
explains why short requests can return full days for both products. Market arrangements
can affect the time zone. The [boundary calculation](benchmarks/formation-boundaries-v1.json)
uses the observed Brussels clock as a planning assumption requiring future confirmation.
The dates below are local delivery dates. Checkpoint times are UTC.

| Component stream | Required quarters | Series × days | Scheduled checks across series | First check, 3 January 2027 |
| --- | ---: | ---: | ---: | --- |
| A44 labels, 38 zones | 306,432 | 3,648 | 10,944 | 12:30 |
| A31 limits, 16 Italian directions | 129,024 | 1,536 | 3,072 | 09:00 |

Both streams have their final scheduled check on 28 December 2027 at 12:00.
The counts describe the study schedule. Actual API calls and publication times
can differ. No trial inputs have been requested. The [source manifest](../data/validation/source-windows-v1.json)
limits the price stream to labels. No acquisition schedule or rights for the
separate Nordic prior-price input have been approved.

Each of the 12 preceding weeks needs 672 quarters of SE1–SE4 for the joint model.
The nominee also needs NO1–NO5. Counting the shared Swedish series once gives
72,576 required cells, including 3,456 delivered before the 1 January 2027 lock
deadline. The first prior interval begins 28 December 2026 at 00:00 UTC.

Of 864 Nordic zone and day combinations, **198 would include reserved outcomes**
if read in full. Over the nine zones, the 22 affected dates would expose
9,936 component and 360 integrated quarters.

- The last local day of every prior window includes the beginning of its own
  component week.
- The first local day also includes the previous component on 22 February,
  26 April, 28 June and 25 October 2027.
- The first local day includes the previous integrated week on 8 February,
  12 April, 14 June, 9 August, 11 October and 13 December 2027.

Require an independently authorized, exact UTC extract upstream of the model.
Keep separate inputs, outcomes, provenance and access records. Check the provider's
value-free intervals with [the calibration validator](../scripts/formation_calendar.py)
before disclosure. Trimming a full response in the model process is too late.
If permitted input vintages and isolation cannot be verified, keep the trial closed.

## Great Britain and Italy

The [market-input check](benchmarks/formation-market-timing-v1.json) verifies the
Great Britain source identities, common hashes, native cadence and full observed
coverage of both historical controls. It also checks the Italian load basis and
the original NO, SE, DK and IT registry dates. Those registries cover their specific
14-day development intervals only. Replace no dates in the historical records.

**British demand.** All 12 component weeks require 4,032 half-hourly national
demand observations in total. The [original adapter](../euroenergy/sources.py)
only includes NESO demand and Elexon FUELHH when both dates are in 2026.
The pinned [NESO dataset](https://www.neso.energy/data-portal/historic-demand-data)
reports a 21-day lag and possible retrospective corrections. Its 2026 resource ID
is `8a4a771c-3929-4e56-93ad-cdf13219dea5`. A 2027 resource and its vintages
remain unverified. Normal settlement timing misses both D+1 and D+7 checks.
This is a projected schedule conflict. Future coverage remains unknown.

The [daily update](https://www.neso.energy/data-portal/daily-demand-update)
describes roughly ten days of settlement lag and
[distinguishes forecasts from outturns](https://www.neso.energy/data-portal/daily-demand-update/demand_data_update).
The [historical November check](benchmarks/gb-late-november-demand-2026.json)
found a 93.09 MW mean absolute difference between Elexon INDO and NESO ND on
432 common half-hours. Do not fill missing ND with a forecast or INDO.

**Preferred proposal for review before any release of outcomes.** Keep the same
ND definition in every case and preserve the D+1 and D+7 receipts, even when
incomplete. Confirm whether an additional receipt at D+22 noon is permitted and
register it prospectively if needed. The last delivery day's check would leave
eight days in summer or nine in winter before W+30 noon. In July, the UTC week
ending 12 July includes two half-hours on 12 July in London. Its illustrative
last check would be 3 August at noon. This calculation assumes no extra publication
delay. It gives no waiver of a missed cutoff. If the approved rules cannot be met,
retain the failed evidence and register a new design before exposure.

**Italian load.** The joint model uses [Terna TotalLoad](https://dati.terna.it/en/download-center)
shares across seven zones. The existing [monthly reader](../euroenergy/terna.py)
only admits specified 2026 months. Each complete January–December 2027 workbook
would include a full integrated week, potentially 8,064 reserved quarters per zone
over the year. Early, partial workbooks may differ. Verify exact delivery coverage
and arrange authorized isolated inputs before access. Unverified 2027 mappings,
monthly files and receipt times remain ineligible.

## Provider evidence and remaining checks

The [G01 source schedule](../data/validation/source-windows-v1.json) applies across
all 12 windows. These public references identify how to check permission. They grant
no trial access. Verify the dated terms, specific product, rightsholder, intended
use, release history and source digest before admission. Do not redistribute raw data.

| Source and intended use | Public evidence and remaining action |
| --- | --- |
| ENTSO-E Transparency Platform, A44 labels, separate prior prices and A09 commercial schedules | [Prices](https://transparencyplatform.zendesk.com/hc/en-us/articles/16647234190100-Energy-Prices-12-1-D) identify exchanges or TSOs as owners. [Scheduled exchanges](https://transparencyplatform.zendesk.com/hc/en-us/articles/16583853635092-Scheduled-Commercial-Exchanges-12-1-F) identify TSOs. Articles 12.1.d and 12.1.f are absent from the [18 October 2023 free reuse list](https://transparencyplatform.zendesk.com/hc/en-us/article_attachments/40921869379729). Confirm each use with the applicable rights evidence. Absence alone does not establish a prohibition or price. |
| ENTSO-E A31 limits, actual load and generation | The same list includes [day-ahead implicit capacity](https://transparencyplatform.zendesk.com/hc/en-us/articles/16647501527188-Offered-Transfer-Capacities-Implicit-11-1-Day-Ahead) under item 10.2. Check CC BY 4.0, attribution, changes and exceptions. Do not extend the listed load forecast to actual load 6.1.a or assume actual generation 16.1.b is covered. See [terms §3.1](https://transparencyplatform.zendesk.com/hc/en-us/article_attachments/40921869376401) and [current versions](https://transparencyplatform.zendesk.com/hc/en-us/articles/40921911218961-Legal-Terms-and-Conditions). |
| Energy-Charts public_power and cbet | The [API](https://api.energy-charts.info/) identifies Energy-Charts.info as the attribution source and defaults to CC BY 4.0 subject to exceptions. Verify returned terms and request limits for each stream. |
| Great Britain demand and generation | [NESO Open Licence](https://www.neso.energy/data-portal/neso-open-licence) requires “Supported by National Energy SO Open Data” for marked datasets. Check the [BMRS licence](https://www.elexon.co.uk/bsc/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/) for FUELHH, applicable BSC status, third-party exclusions and required year-specific attribution. Contains BMRS data © Elexon Limited copyright and database right 2026. |
| Nordic settlement and Danish inputs | [eSett open data](https://opendata.esett.com/terms) provides public access subject to corrections and restrictions. Verify EXP15/16 versions and downstream permission separately. [Energinet](https://energidataservice.dk/terms-and-conditions) specifies CC BY 4.0 with credit and change notices for Energi Data Service. Check the actual Danish input, including any ENTSO-E fallback, independently. |
| Italian TotalLoad and GenerationPlants | The [Download Center](https://dati.terna.it/en/download-center) documents access. The [developer portal terms](https://developer.terna.it/API_Terms_of_Use) concern a separate service. Neither is used here as proof of onward permission for spreadsheet extracts. Verify the specific rights and versions. |

## Reproduce the checks

Use the [G01 environment](validation-protocol.md) with the original private historical
archives and unused output names. No network or trial data is needed. The second
command uses the pinned [historical report](benchmarks/formation-sources-v1.json).
It does not trust a new local report automatically.

```powershell
$dir = 'outputs/data-foundation/g02'
python -B -m scripts.formation_sources --output "$dir/sources-repeat.json"
python -B -m scripts.formation_boundaries --output "$dir/boundaries-repeat.json"
python -B -m scripts.formation_market_timing --output "$dir/market-timing-repeat.json"
python -B -m pytest -q tests/test_formation_sources.py tests/test_formation_boundaries.py tests/test_formation_market_timing.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

All three reports reproduced byte for byte. The source checks affect the eligibility
of a comparison. They provide no independent price scores and qualify no region.

The G02 checks passed 106 focused tests including 14 new source tests. The full
suite passed 975 tests. The foundation verifier confirmed agreement across all
25 reports, a sealed forecast holdout and unverified pilot release.
