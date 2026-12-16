# G02 independent reproduction and trial readiness

The [historical input audit](price-formation-dependencies.md) reconstructs the
offer capacities and checks every scored trade limit and fixed schedule.
It identifies gaps in demand and renewable inputs that remain outside the
original diagnostic exclusions.

The [matched historical scorecard](price-formation-scorecard.md) combines the
three frozen cases by week, season, price zone and signed spread. It also checks
the candidate’s minimum shortfall quarter by quarter. Fresh evidence is still
required for any qualification.

The [native dispatch and shortage checks](price-formation-dispatch.md) compare
generation on the original reporting intervals and quantify the system-wide
effect of fixed schedules. These additional historical checks retain the incumbent.

The [source and timing review](price-formation-sources.md) checks actual historical
delivery boundaries, the 2027 calendar, UK settlement delays and the exposure risk
from Italian monthly workbooks. It leaves the original registration unchanged.

**Keep the joint incumbent. Trial access remains disabled.** The
[historical nomination](price-formation-decision.md) is reproducible. The
[readiness inventory](benchmarks/formation-readiness-v1.json) records evidence
available at 23:12 UTC on 15 December 2026. No trial outcome was retrieved.
It does not certify third-party access history, rights, power or an entrant lock.

## What was independently checked

The [reproduction](../scripts/formation_reproduction.py) verifies the Git objects
and current checkout against the two pinned source trees. All 291 Python files
in `euroenergy` and `scripts` at control commit `d2b07bc` remain identical
in candidate commit `43413c2` after line-ending normalization. The latter contains
309 Python files. The digest covers sorted paths and file content hashes and
is distinct from the native Git tree identifier. The record also includes
historical environment, configuration and unfitted model declarations.

A second implementation recomputes each preceding week’s median using the
336th and 337th sorted quarter-hour prices. It verifies the EIC, native units,
sequence and delivery boundaries of the five Norwegian B12 zones, then changes
only their bids. It needs no carbon workbook, fuel prices, previous production or
trial observation to calculate the bid. The solution uses the original demand,
capacity and corridor inputs. Outcome prices are attached after clearing.
The market solver and metric definitions are shared with the development study.

Two independent invocations reproduced all six aggregate input hashes and all
4,032 historical candidate solves per invocation. Both matched full and clean
scores, dispatch reconciliation, diagnostic exclusions, shortage accounting
and the Great Belt breakdown exactly. The same 20,160 prior Norwegian price
cells entered each invocation. Repetition adds no new evidence of accuracy.

## Calendar and possible exposure

The [calendar check](../scripts/formation_calendar.py) reads only the registered
design, source rules, historical geography and nomination metadata. It builds no
requests. The 12 component weeks would require 306,432 matched prices, 137,088
signed spreads and 217,728 free exchange observations. Every integrated week
remains reserved. The first historical-input dependency for the January replay
starts at 00:00 UTC on 28 December 2026. The final evidence deadline is
12:00 UTC on 26 January 2028. Neither date grants access.

All 2027 replay weeks start on Monday at 00:00 UTC. The prior interval starts
seven days earlier and ends immediately before that Monday. The dates in the
first two columns are inclusive. Deadlines follow the registered W+30 rule.

| Prior dates, UTC | Component dates, UTC | Evidence deadline, 12:00 UTC |
| --- | --- | --- |
| 28 Dec 2026–3 Jan 2027 | 4–10 Jan | 10 Feb 2027 |
| 8–14 Feb | 15–21 Feb | 24 Mar 2027 |
| 22–28 Feb | 1–7 Mar | 7 Apr 2027 |
| 12–18 Apr | 19–25 Apr | 26 May 2027 |
| 26 Apr–2 May | 3–9 May | 9 Jun 2027 |
| 14–20 Jun | 21–27 Jun | 28 Jul 2027 |
| 28 Jun–4 Jul | 5–11 Jul | 11 Aug 2027 |
| 9–15 Aug | 16–22 Aug | 22 Sep 2027 |
| 30 Aug–5 Sep | 6–12 Sep | 13 Oct 2027 |
| 11–17 Oct | 18–24 Oct | 24 Nov 2027 |
| 25–31 Oct | 1–7 Nov | 8 Dec 2027 |
| 13–19 Dec | 20–26 Dec | 26 Jan 2028 |

**Exact UTC intervals overlap zero reserved quarters.** Expanding each prior interval
to full Oslo or Stockholm delivery days would also request 1,104 component and
40 integrated quarters per zone over the 12 windows. For example, the last four
quarters for the first calibration are on the local delivery day of 4 January.
The other 92 belong to the component week. The local day of 8 February also
contains four quarters of the reserved integrated week ending that morning.
The October clock change has 100 native quarters on 31 October.

Use `check_prior_intervals` only with verified, value-free delivery metadata
before any potentially revealing access. It rejects declarations with extra or
missing quarters, repeated cells, wrong native cadence, auction or zone. Exact
coverage alone grants no permission. A supplier returning whole days would need
a separately authorized means of isolating the prior slice upstream. Do not
open the full file in the calibration process and trim it afterwards.

## Outstanding evidence

| Dataset or decision | Scope and dates | Current evidence and consequence | Required resolution |
| --- | --- | --- | --- |
| Lagged ENTSO-E A44/A01 EUR/MWh at PT15M | SE1–SE4 and NO1–NO5 on every prior interval above | The joint case requires 32,256 Swedish cells. The candidate adds 40,320 Norwegian cells. The registered price stream is restricted to labels. The historical eligibility of these prior windows gives no permission to reuse a trial stream. No request was made. | Confirm separately permitted input vintages, sequence, delivery slicing, release and receipt history and dependency rules before any use. Retain the registered model if a permitted feed is unavailable. |
| Evaluation prices, native generation, commercial exchanges and capacity | All component dates above. A44, Energy-Charts, NESO, Elexon, ENTSO-E A09/A31, eSett and Terna per [source schedule](../data/validation/source-windows-v1.json) | Future observations are unavailable. No trial snapshots have been admitted. Original calibration and measured output must stay separate. | Verify provider version, rights, deadlines and mappings for each stream. Preserve failures and later revisions in separate records. No substituted or imputed observations. |
| Entrant evidence | Before 1 January 2027 00:00 UTC | Historical references are available for the national, joint and candidate models. The source permissions and versions for trial use, evaluation implementation and access records are outstanding. An integrated entrant has no submitted artifacts in this review. | All four roles require independently verified artifacts under the [G01 protocol](validation-protocol.md). The historical inventory fails the lock check. |
| Acceptance and uncertainty | Before any outcome exposure | Buyer and model-owner approval is unverified. ES is provisional. The five development weeks lack winter coverage. The synthetic sensitivity cannot resolve power or temporal dependence. | Confirm thresholds and target, then establish power and independence. If inadequate, register a larger seasonal panel before access. |

A late, absent or changed entrant after the deadline, or prior exposure of the
reserved sample, requires new dates. The clock check distinguishes those outcomes
from a still-open registration window. It does not authenticate timestamps.
The DE-LU forecast holdout remains excluded throughout.

## Decision arithmetic

The [calculation](../scripts/formation_criteria.py) accepts paired weekly loss
summaries. The [tests](../tests/test_formation_criteria.py) construct synthetic
inputs. The calculation reads no observations, qualifies no region and grants
no release authority. It requires the caller to verify common timestamps, sources,
complete native coverage and independence upstream. The production trial reader
and its permissions remain outstanding.

The tests exercise the proposed G02 conditions at their numerical boundaries.
Three whole weeks per season receive equal weight. The 15% price reduction and
2% dispatch deterioration limits are inclusive. The national price comparison,
the positive lower endpoint of the paired 95% interval and the provisional
Spanish price gain are strict. Spread error must match or beat the better
control. The generation and exchange comparisons use the joint incumbent.
Artificial supply and absorption are evaluated separately. A smaller total
unexplained deficit cannot hide a new shortfall. Increases above 5% are flagged
by zone. Near-zero controls use the registered absolute tolerance and withhold
relative claims. Missing seasonal blocks or unverified independence leave
the statistical comparison inconclusive.

## Reproduction

Use the [G01 environment](validation-protocol.md) and original private G02 files.
The readiness check verifies the historical nomination with its original run
hashes, which include timings. A new experiment has different timestamps and
cannot silently replace that run. Use new output paths for repeat checks.

```powershell
$dir = 'outputs/data-foundation/g02'
python -B -m scripts.formation_reproduction --folder "$dir/development-02" --panel "$dir/panel-01.json" --output "$dir/reproduction-repeat.json"
python -B -m scripts.formation_calendar --output "$dir/calendar-repeat.json"
python -B -m scripts.formation_readiness --base "$dir" --output "$dir/readiness-repeat.json"
python -B -m pytest -q tests/test_formation_reproduction.py tests/test_formation_calendar.py tests/test_formation_readiness.py tests/test_formation_criteria.py tests/test_validation_controls.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

The two reconstruction reports have SHA-256
`7703dff0b2bdd1f356d3c648b33f66d48eb96a2590a861edb2c689c2dbbc2968`.
The calendar has SHA-256
`dfdc34bf9eebab914ef2c25351d929de139dd67b46a87887b23eca6c9c11f1a1`.
The readiness command expects verified originals `reproduction-01.json` and
`calendar-01.json` alongside the original development receipts. Its timestamp and
calendar disposition may change as the deadline approaches. The rollback command
in the [decision record](price-formation-decision.md) remains valid.

The full suite passed 961 tests. The foundation verifier confirmed agreement
across 25 reports, a sealed forecast holdout and unverified pilot release.
