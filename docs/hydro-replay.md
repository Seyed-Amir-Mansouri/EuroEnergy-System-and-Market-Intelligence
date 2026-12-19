# G04 · Continuous water-value replay through 2050

The [completed comparison](hydro-decision.md) reduced unserved energy
by 21.69%. The original configuration remains selected for G05 under
the 50% advancement rule.

The [six-episode comparison](hydro-episodes.md) selected terminal water
values for a single challenge against the [original allocation](hydro-reference-v1.md).
The [study plan](../data/validation/hydro-replay-v1.json) and
[run manifest](../data/validation/hydro-replay-lock-v1.json) are frozen at
`61366d5`. This study uses private, conditioned planning simulations.
It requires no metered observations, external requests or reserved
forecast or qualification data.

## What changes

The only new input is `reservoir_terminal_value_eur_per_mwh_by_profile`.
The original offer costs, dated reserve calculation, weather, demand,
transfer limits, fleet, capacities, starting stocks and all other original
input fields remain in place. The seven reservoirs take the next-day
marginal values from the six verified representative years, with the
original profile calendar. Other stores keep their original values.
The dispatch reads the value for the last quarter in each lookahead.

A single continuous trajectory covers 8,794 days from 3 December 2026 at
23:00 UTC to 31 December 2050 at 23:00 UTC, end exclusive. The solver
initializes each reservoir once from its dated limits. Subsequent
windows carry the preceding committed water, battery charge and usage of
response budgets. The final window has only 24 hours available. All
other windows include a second day of lookahead. Each contributes only
96 quarters to the reported energy and duration.

## Decision rule

Advance the challenger for G05 engineering only if the physical checks
pass and its unrounded unserved energy is at most **34,781,966.35547003 MWh**,
half the original **69,563,932.71094006 MWh**. Retain the original on a
miss. An unfinished run cannot establish the decision. Investment,
forecast and commercial qualification require separate evidence.

The first audit reconstructs constraints, continuity, daily response
usage and the terminal values. A second calculation pairs every quarter
across the two archives. It checks the raw inputs, reconciles numerical
reserve adjustments using each opening stock, and verifies all water
and area balances. It also checks import feasibility with simultaneous
directional transfers.

Every increase in unserved MWh must equal the reductions in local
generation, net imports and storage delivery plus the increase in
pumping or battery charging. Decreases must satisfy the same relation
with signs reversed. Both directions are reported separately by area.
Annual and seasonal differences and the effect of excluding each
complete year describe sensitivity within this chronology. Repeated
planning profiles limit inference about other weather histories.

The [handoff check](../data/validation/hydro-handoff-v1.json) reads the
two completed archives again. It assigns each change to named offers,
corridors and stores using the declared endpoints. It totals the smaller
of regional increases and decreases within each quarter, then compares
the remaining increases and decreases across time. These two offsets
show how a small net change can mask large regional gains and losses.
They cannot identify the destination of individual MWh or establish
which part of a reservoir release was shifted between days.

## Reproduction

Use the [documented environment](validation-protocol.md#reproduce-the-checks)
with the [verified episode inputs](hydro-episodes.md#reproduce-the-comparisons).
Run from the repository root with one numerical worker per solve. No
network access is needed. The original job uses `continuous-01`, with
`native-01` and `pairs-01` for the two audits. The commands below use
a fresh output name and the original matched episode evidence.

```powershell
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -B -m scripts.hydro_replay solve continuous-02
python -B -m scripts.hydro_replay audit continuous-02 native-01
python -B -m scripts.hydro_decision continuous-02 native-01 pairs-01
python -B -m scripts.hydro_handoff continuous-02 native-01 pairs-01 trace-01
```

If reproducing the episodes in a fresh directory, add
`--episodes matched-02` to the solve command. The registered comparison
must reproduce exactly. Elapsed worker time may differ. The solver
refuses to overwrite a run or use a different input or source version.
Each subsequent stage requires the previous stage to finish.

Under `outputs/data-foundation/g04/full-v1/<run>`, `dispatch` stores the
compact chronology, `audits/<audit>` stores the native verification and
`accounting/<attempt>` stores the matched result and daily ledgers.
`energy.npz` uses area columns and `water.npz` uses asset columns.
`network.npz` stores the four optimistic bounds in MW for every quarter,
with zero rows outside shortages, plus daily shortage duration and peak.
Receipts and checksums identify all source files and results. The
private archives stay local.

`handoff/trace-01/handoff.json` binds the decision to the exact
configuration, dispatch archive and index that G05 can use. The private
`events.npz` contains one row per area and quarter where shortage
changed. Its zero-based quarter index counts from the beginning of the
simulation. The area index refers to the embedded `areas` vector. The
four contributions are in MW, with positive values increasing unmet
load. Multiply by 0.25 hours to convert to MWh. Counts above 0.00001 MW
are separate from the complete signed accounting. The trace never
changes the primary decision or starts G05.

## Limits of the input evidence

The [existing hydro checks](pilot-validation.md#dated-scenario-bridge-and-annual-calibration-checks)
identify discrepancies that matter for interpreting the results.
The annual reference dashboards are contextual evidence from other
studies. They provide no new dispatch inputs here.

| Planning area | Source comparison already on record | Treatment in G04 |
| --- | --- | --- |
| SE01 | In 2050 WS091 the dashboard exceeded the proposed weekly interpretation of `MAX_TURB_EN` in 10 of 53 weeks. Its hourly output stayed within turbine power. | Preserve installed power and the full dated reserve. A weekly energy cap inferred from this column could conflict with the source dispatch. |
| NOS3 | The same weekly interpretation produced 7, 6, 7 and 7 exceedances in 2030 WS003, 2035 WS032, 2040 WS065 and 2050 WS091 respectively. Changing the week boundary alone did not settle the discrepancy. | Keep the original bounds. Effective units, timing and application need source clarification before changing them. |
| PT00 | The 2050 dashboard reported 4,743 MW of open-loop generation against 4,469.4 MW of reported installed capacity. | Preserve the capacity input. The output discrepancy does not establish additional generation capability. |

These are source interpretation limits. They cannot establish a volume
of supply that the simulation should have made available. Likewise,
the conditioned electricity demand includes uses that can respond in a
joint sector model. The replay holds them fixed. Allowing them to fall
would confound the effect of water policy.

## Recovery after an interruption

The [recovery record](../data/validation/hydro-recovery-v1.json)
preserves two interrupted attempts. The original worker stopped after
2,293 days. Recovery verified every saved ZIP member and the complete
index in 73.404 seconds. The 141 storage states and 24 response budgets
matched the opening at 23:00 UTC on 14 March 2033. The checkpoint
carries 9,464.452 seconds of solver work into the cumulative runtime.

The first resumed worker reached day 4,252 before Windows denied the
next journal replacement. A progress read shortly before the failure
may have held the file open. The precise source of the conflict is
unknown. Temporary directory cleanup removed that worker's staged data.
It cost another 9,118.718 seconds and supplied no observations to the
decision.

The second retry, `resumed-02`, uses the registered `recovery-01`
checkpoint and starts again on day 2,294. It keeps staged files on
exception and retries only the original journal write on transient
Windows file locks. No numerical code or scenario setting changes.
During dispatch, use the worker handle and index file size for progress.
Opening the live journal can interfere with atomic replacement.

To reproduce the protected retry from this precise saved checkpoint
in a fresh directory, use the following commands.

```powershell
python -B -m scripts.hydro_recovery repeat-01 recovery-01
python -B -m scripts.hydro_replay audit repeat-01 native-01
python -B -m scripts.hydro_decision repeat-01 native-01 pairs-01
python -B -m scripts.hydro_handoff repeat-01 native-01 pairs-01 trace-01
```

### Recover a different stopped attempt

Use recovery only after the worker stops. A complete native checkpoint
with `checkpoint.json` can be used directly. If only a staged journal
survives, recover the committed ZIP members and their exact carryover
state. Use fresh output names and the original input file. Confirm that
there is one staging directory for this attempt before using it.

```powershell
$base = 'outputs/data-foundation/g04/full-v1'
$source = "$base/continuous-02"
$journal = @(Get-ChildItem -LiteralPath "$source/dispatch" -Filter committed_window.json -Recurse)
if ($journal.Count -ne 1) { throw 'Expected one journal from the stopped attempt' }
python -B -m euroenergy scenario-recover --staging-dir $journal[0].DirectoryName `
    --inputs "$source/scenario.json" --output "$base/rebuilt-01"
if ($LASTEXITCODE) { throw 'Recovery failed' }
python -B -m scripts.hydro_replay solve continued-01 --resume "$base/rebuilt-01"
```

Reapply both audits and the handoff check to `continued-01`.
A partial window is solved again.
Do not start a later year independently or initialize a new stock level.

## Rollback

The original reference remains in place. To select it for downstream
analysis and check its identity, use the following paths and commands.
No history or output deletion is needed.

```powershell
$reference = 'outputs/data-foundation/commodities/other-non-res'
$inputs = "$reference/continuous-inputs/scenario.json"
$dispatch = "$reference/continuous-2026-2050-resumed"
python -B -c "from scripts.hydro_reference import control, evidence; control(evidence()[1])"
python -B -m scripts.verify_hydro_reference baseline-01
```
