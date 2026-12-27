# Backend

Production backend for one cooperative clearing node.

The package is a modular monolith. Domain modules do not import HTTP or ORM
frameworks. Runtime configuration contains paths to secret files, never secret
values.

Common commands:

```text
coopctl init-node
coopctl seed-demo
coopctl worker
coopctl worker-health
coopctl stress-clearing --seed 42 --members 100 --weeks 27 --weekly --benchmark
coopctl stress-clearing --seed 42 --members 100 --weeks 27 --weekly --dependencies --liquidity
coopctl stress-clearing --seed 42 --members 100 --weeks 27 --reserve --recovery
coopctl stress-clearing --seed 42 --members 100 --weeks 27 --distress
coopctl stress-clearing --seed 42 --members 100 --weeks 27 --workout
coopctl stress-clearing --seed 42 --members 100 --weeks 27 --capacity
coopctl stress-clearing --seed 42 --members 100 --weeks 32 --production
coopctl stress-clearing --seed 42 --members 100 --weeks 32 --cycle
coopctl stress-clearing --seed 42 --members 100 --weeks 32 --chain
coopctl export-openapi --output /tmp/openapi.json
```

The [clearing stress suite](../docs/clearing_stress.md) runs on synthetic inputs
without node settings, database access or signing keys.
The `--dependencies` option compares supplier choices under [single-payer
interruptions](../docs/payment_dependencies.md) over weeks 10–13. The `--liquidity` option adds [matched order and funding trials](../docs/liquidity_limits.md).
Use `--reserve` for [joint defaults](../docs/collective_reserve.md) and `--recovery` for [three successive shocks, payout caps and fund replenishment](../docs/adaptive_reserve.md).
Use `--distress` to [carry personal cash and unpaid principal](../docs/prolonged_distress.md) through an extended payment stop and a relapse during replenishment.
Use `--workout` to [compare repayment schedules, credit admission and funded reciprocal purchases](../docs/debt_workout.md) under identical shocks, with and without initial cash loss.
Use `--capacity` to [compare supplier substitutions under production and payment constraints](../docs/demand_optimization.md) on the same recovery book.
Use `--production` to [plan shared material and equipment use and compare production costs and 84-day payment outcomes](../docs/production_planning.md). The production experiment uses 32 weeks of synthetic data including the crisis history.

Use `--cycle` to [compare additional orders across three funded runs with material and equipment renewal](../docs/production_cycle.md). Both experiments can run together.

Use `--chain` to [test local suppliers, wages and failures of prepaid deliveries](../docs/internal_supply.md). The three liquidity scenarios share the same contracts. Each failure replays a selected group with no replacement orders.

Use `--restart` to [compare staged advances, partial deliveries and restart](../docs/staged_recovery.md). The report identifies matching groups, payments from committed cash and sales recovered relative to stopping. The simulation needs no database.

Use `--continuity` to [compare recovery funding, supplier substitution and further delivery failures](../docs/production_continuity.md). The comparison tracks actual purchases, missed shocks, stock, production and readiness at day 84.

Use `--resilience` to [compare 12 and 24 months of production](../docs/production_resilience.md) for the same eligible buyers. The projection carries actual cash, debts and stock, limits cumulative contributions and tracks exposure to common suppliers.
