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
