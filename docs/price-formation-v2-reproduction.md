# Reproduce the G02 v2 historical comparison

Use the [G01 environment](validation-protocol.md#reproduce-the-checks) from
the repository root. The [study](../data/validation/formation-development-v2.json)
and [source review](price-formation-v2-sources.md) cover six known historical
weeks, including the separate March diagnostic. The original [control and
gap checks](price-formation-v2.md) can be rerun independently.

The calculation needs the original private replay archives, native labels,
prior generation and Nordic prices, the 2026 TYNDP common technology workbook,
the six THE gas receipts, the filtered G02 commodity extract and the original
G02 control and development outputs. All commands below run offline. No
trial calendar, new data capture or forecast access is part of this procedure.

## Frozen comparison

1. The [registration](../data/validation/formation-development-v2.json) at
   `45f7c12` fixed the cases, clocks, screens and exclusions.
2. [Input construction](../scripts/formation_v2_cases.py) at `7952b2d`
   verifies the prior-only thermal peak, low-bid and reservoir inputs.
   The original gas case and water nomination must reproduce their input
   hashes in every week.
3. [Evaluation](../scripts/formation_v2_evaluation.py), [selection](../scripts/formation_v2_selection.py)
   and the [runner](../scripts/formation_v2_run.py) were committed at
   `887dc2e` before solving. The [input lock](benchmarks/formation-freeze-v2.json)
   at `f784435` fixes the original source tree and environment, configurations,
   source manifests, private cost digest and all 66 input hashes. Two builds
   matched before solving. The lock applies to local historical development.
   The original independent study registration remains unchanged.

Use unused paths for every invocation. Repeating the freeze produces a
private check against the committed plan. The solver always compares the
reconstructed inputs with the committed lock before the first solve.
A new Git HEAD can give the standalone freeze a different commit and tree.
Compare its configuration, window, source and case hashes. Never replace
the original lock to accommodate a failed replay.

```powershell
$base = 'outputs/data-foundation/g02-v2'
python -B -m scripts.formation_v2_plan
python -B -m scripts.formation_v2_run --freeze --output "$base/freeze-repeat"
python -B -m scripts.formation_v2_run --solve --output "$base/solve-repeat"
python -B -m scripts.formation_v2_run --report "$base/solve-repeat" --output "$base/report-repeat"
python -B -m scripts.formation_v2_evidence --solve "$base/solve-repeat" --report "$base/report-repeat" --output "$base/evidence-repeat.json"
python -B -m pytest -q -rs --tb=short tests/test_formation_v2_plan.py tests/test_formation_v2_gaps.py tests/test_formation_v2_cases.py tests/test_formation_v2_evaluation.py tests/test_formation_v2_evidence.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

The runner records failures separately and requires all six weekly checksums
before reporting. Keep any incomplete directory for diagnosis. The aggregate
reader recomputes the selection using the frozen code, then checks the
private report and all detailed group metrics. Solver and wall times vary.
For the same solved files the aggregate should reproduce exactly. A new
solve has new run hashes because the weekly files include runtime.

The recorded run used `freeze-01`, `solve-01`, and `report-01` under
`outputs/data-foundation/g02-v2`. Two independent aggregations of that
solve reproduced the [evidence file](benchmarks/formation-evidence-v2.json)
byte for byte. All 32 focused tests and all 1,069 full-suite tests passed.
The foundation verifier found agreement across 25 reports. The forecast
holdout remained sealed and pilot release remained unverified.

## Interpretation

- The primary comparison uses five full weekly means with equal weights.
  Each case uses the same fixed label membership, joint profile weights and
  signed borders. The diagnostic exclusion is the union across cases. A
  native interval is flagged if any of its quarters is flagged. Empty
  groups have no estimate. Invalid net production, absent timestamps and
  missing values stay visible in coverage.
- The private weekly JSON contains raw denominators, area-level energy
  accounts, simultaneous shortfall bounds, native changes and signed
  Great Belt errors. Shortage certification solves an independent MW
  minimization problem and checks a network cut. An optional-schedule
  calculation can reduce fixed schedules towards zero without reversing
  them. Both ends must balance. Cases share bounds only for identical area
  capacities, demand, topology and directional constraints within tolerance.
- The private report's `groups.json` contains per-zone and signed spread
  results, all capture profiles and seasonal comparisons. `results.json`
  contains each screen, eligibility, timing and selection outcome. The
  separate aggregate export omits raw prices, bids and contract data.
  Great Belt categories use each model's own binding direction. A change
  in membership can change conditional averages. Use full paired errors
  to compare cases.
- An observed start is an aggregate country and fuel reading moving from
  zero to positive MW. Simulated zeros use the model's 0.00001 MW tolerance.
  Use adjacent paired readings at the same native cadence. Never bridge
  gaps or week boundaries. These measures cannot establish an individual
  plant start, ramp limit, outage or commitment cost.

## Rollback

Production continues to use the joint control. The historical comparison
has no deployment step. To recover the original control outputs independently,
choose a new path and run the frozen reference solver.

```powershell
python -B -m scripts.formation_clearing --output outputs/data-foundation/g02-v2/control-rollback/clearing.json
```
