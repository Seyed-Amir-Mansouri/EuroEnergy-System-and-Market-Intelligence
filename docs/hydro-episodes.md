# G04 · Reservoir decisions in six shortage episodes

This is a planning diagnostic using the [conditioned continuous simulation](hydro-reference-v1.md).
The six episodes were already known to contain shortages. They test how the
model dispatches stored water when demand and supply are under pressure.
They cannot establish performance on unseen market data.

## Design

The [initial plan](../data/validation/hydro-episodes-v1.json) at
`4167731` fixed these cases and the ranking rule. Each start is 23:00 UTC.
Each case covers fourteen days in two seven-day blocks. A 48-hour solve
commits only its first 96 quarters and carries the resulting stock and
remaining daily response budget into the next solve.

| Focus | Start | Reason |
| --- | --- | --- |
| SE1, SE01 | 17 Aug 2035 | Summer peak |
| SE1, SE01 | 26 Nov 2040 | Winter peak |
| NO5, NOS3 | 28 Mar 2030 | Two spring shortage episodes |
| NO5, NOS3 | 6 Feb 2043 | Winter carryover |
| SE1, SE01 | 1 Sep 2050 | September lookahead |
| Portugal, PT00 | 8 Oct 2050 | October lookahead |

The archive provides the exact 48-hour physical inputs and the matched
control dispatch. Original costs come from the corresponding phase of the
planning configuration. Each first control day must reproduce the archived
dispatch, prices, transfers and stocks within 0.00001 in their respective
units. The two alternatives use the same seven reservoirs and the
[verified daily guidance](benchmarks/hydro-guidance-v1.json).

* **Water value** changes the value assigned to stock left at the end of
  the lookahead.
* **Soft stock** charges €30 per MWh below an explicit daily preference.
  A shortfall against a preference is accounted for separately from unmet
  electrical demand. The hard physical reserve remains binding.

The ranking adds each store's positive closing depletion relative to
the control, multiplied by discharge efficiency, to unserved MWh. Extra
water at a different location earns no credit. Ties use raw unmet energy,
then system duration, then water value. The leading challenger gets one
continuous comparison against the archived reference. The full run must
clear its own performance and physical checks.

## Reproducing the hard reserve

The [first attempt](benchmarks/hydro-episodes-incomplete-v1.json) stopped
short of the required comparison. Two soft-stock solves were infeasible.
Their input floors had already been reconciled for the control's opening
water. Changing dispatch also changes the numerical reachability of a
binding reserve.

| Start of failed solve, UTC | Case | Largest unreachable floor | Location |
| --- | --- | ---: | --- |
| 5 Apr 2030 23:00 | Norwegian spring | 0.000000132 MWh | FR00:HRI |
| 14 Sep 2050 23:00 | Swedish autumn | 0.000001907 MWh | FR00:HRI |

Neither failure supports an inference about shortage in France. The
calculation had reused the control's state-dependent rounding. The
attempt took 1,335.233 summed worker seconds. All its partial files and
costs remain under `episodes-v1/first`. No ranking used this attempt.

The [common reserve calculation](../data/validation/hydro-reserve-v1.json)
at `06ceae9` recovered the original dated minimum before that last numerical
step. Rebuilding it took 27.127 seconds. Applying the production rounding
rule to each control opening reproduced the archived minimum exactly for
all 84 lookaheads. The [second plan](../data/validation/hydro-episodes-v2.json)
at `81664d7` repeats all six comparisons from day one. Each solve starts
from its own incoming stock. It uses the common reserve and the original
reachability calculation. No new slack, starting water or tolerance was added.

## What imports can cover

At each shortage quarter a separate transport calculation credits every
area with all available generation, including demand response unconstrained
by its daily budget. The first calculation allows discharge at rated power.
The second caps discharge by stock after inflows, minimum reserves and
conversion losses. Both omit the obligation to preserve water for later.

For each calculation, first pool supply across the entire system. Then
route it simultaneously through the signed corridor bounds. A flow that
must run in one direction is applied first. The remaining capacity is
available to a maximum-flow calculation. Supply and capacities round up
to whole kW and deficits round down. The extra gap under directed limits
measures the effect of those limits in this optimistic calculation.
Water and transmission interact, so the order of the two restrictions
matters. The unresolved remainder can include competing uses of water,
costs and constraints that couple different hours.

An import ceiling binding during a shortage cannot by itself establish
the benefit of expanding a line. The optimistic gaps also overlap with
the [local supply decomposition](hydro-reference-v1.md).

## Results

The [verified comparison](benchmarks/hydro-episodes-v2.json) covers
8,064 committed quarters and 967,680 area-quarters per policy. The six
opening controls matched every recorded field exactly. The largest
numerical reserve adjustment was 0.000005046 MWh. Both policies
completed all cases. Their combined solve and accounting time including
opening controls was 1,156.984 worker seconds, with a further 74.631
seconds for verification and reporting. No purchases or external
requests were made.

| Policy | Unserved GWh | System hours | Closing depletion GWh | Ranking total GWh |
| --- | ---: | ---: | ---: | ---: |
| Original | 1,577.59 | 775.00 | 0.00 | 1,577.59 |
| Water value | 1,555.78 | 780.25 | 1,109.82 | 2,665.60 |
| Soft stock | 1,292.24 | 663.50 | 3,157.24 | 4,449.48 |

Closing depletion counts each store's loss of deliverable energy once
per episode. It ignores positive differences at other stores, so it
can exceed the system's net reduction in stored energy. The ranking
total is a conservative screening metric. Only the first column measures
unserved demand.

| Episode | Original GWh | Water value GWh | Soft stock GWh |
| --- | ---: | ---: | ---: |
| SE1 summer | 170.35 | 170.35 | 141.30 |
| SE1 winter | 480.78 | 480.78 | 386.40 |
| NO5 spring | 252.36 | 252.36 | 241.78 |
| NO5 winter | 131.95 | 110.14 | 73.91 |
| SE1 autumn | 402.07 | 402.07 | 405.00 |
| Portugal | 140.08 | 140.08 | 43.86 |

**Water value** reduced total shortages by 21.81 GWh (1.38%).
Omitting the NO5 winter episode removes the entire net gain to numerical
precision. System shortage duration increased by 5.25 hours. Summed
over the six episodes, SE01 improved by 22.78 GWh and NOS3 by 13.56 GWh,
while NOM1 worsened by 14.53 GWh. Across individual quarters and areas,
194.33 GWh of decreases coincided with 172.52 GWh of increases elsewhere
or at other times. Net savings were 9.94 GWh in the first weeks and
11.87 GWh in the second weeks.

**Soft stock** reduced shortages by 285.35 GWh (18.09%). The Portugal
episode contributed 96.22 GWh. Swedish autumn worsened by 2.93 GWh.
Leaving one case out at a time gives savings between 189.12 and
288.28 GWh. The much larger closing depletion leaves the cost of
replenishing stocks outside these short cases uncertain.

With unlimited transfers, the optimistic calculation found enough
instantaneous supply in every shortage quarter. Applying actual
directional bounds left at least 0.133 GWh unmet under rated
discharge. With inherited usable stocks and the same bounds, this rose
to 30.062 GWh for the original, 56.926 GWh for water value and 4.247 GWh
for soft stock. Most observed shortfalls cannot be attributed from
these instantaneous limits alone.

**Decision** — Keep the original as the incumbent. Water value ranked
first among the two alternatives after accounting for closing depletion,
so it proceeds to the [single continuous test](../data/validation/hydro-replay-v1.json).
The alternative with the largest short-run raw improvement remains
recorded. Neither policy has earned qualification.

## Reproduce the comparisons

Use the [documented environment](validation-protocol.md#reproduce-the-checks)
and the private physical inputs specified in the [reference guide](hydro-reference-v1.md).
The following preparation commands are needed only if the corresponding
directories under `outputs/data-foundation/g04` are absent. They refuse
to replace existing runs. The registered hashes apply to the solver and
its numerical environment at the study revision.

```powershell
python -B -m scripts.hydro_reference baseline-01
python -B -m scripts.hydro_guidance curves-02
python -B -m scripts.hydro_floor reserve-01
```

Use a new name to solve the six cases, then reconstruct their ledgers and
check the decision. To recheck the original second attempt, run the last
two commands with `matched-01`. The control comes directly from the
unchanged continuous archive. Selecting it requires no solver rollback.

```powershell
python -B -m scripts.hydro_episodes matched-02
python -B -m scripts.hydro_episodes matched-02 --verify
python -B -m scripts.hydro_episode_report matched-02
python -B -m pytest -q -rs --tb=short tests/test_hydro_floor.py tests/test_hydro_episodes.py
```

The original run used three separate workers with independent output
directories for the six cases. Summed worker time can exceed elapsed
wall time. Running the cases in series uses the same clocks, inputs and
decision rule. The first attempt can be traced in the history at
`4167731`, including its [source manifest](../data/validation/hydro-episodes-lock-v1.json).
The [rerun manifest](../data/validation/hydro-episodes-lock-v2.json)
binds the updated code and unchanged engine.
