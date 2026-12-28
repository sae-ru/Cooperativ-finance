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
coopctl stress-clearing --loss-coverage --members 100 --seed 42
coopctl stress-clearing --insurance --insurance-months 60 --seed 42
coopctl stress-clearing --insurance-premiums --premium-surge 40 --premium-buffer 40 --seed 42
coopctl stress-clearing --joint-crisis --insurance-months 60 --seed 42
coopctl stress-clearing --coordinated --storage 12 --discount-bps 2000 --pace-bps 10000 --seed 42
coopctl export-openapi --output /tmp/openapi.json
```

The [clearing stress suite](../docs/clearing_stress.md) runs on synthetic inputs
without node settings, database access or signing keys.
Use `--insurance` for [mutual insurance and collateral recovery](../docs/mutual_insurance.md).
It runs four strategies over 12 to 120 months on a separate synthetic portfolio.
Use `--insurance-premiums` to [test the impact of premiums on payments](../docs/insurance_premiums.md). The four matched runs share the same income, invoices and claims. Adjust `--premium-income`, `--premium-surge`, `--premium-buffer` and `--premium-cap-bps` to stress available cash and future orders.

Use `--joint-crisis` to [compare fixed and forecast reserves](../docs/liquidity_forecast.md) with and without premiums on identical shocks. Inspect `joint_crisis.trials[].timeline`. Adjust `--raw-cut-bps`, `--demand-cut-bps` and `--reserve-bps` independently.

Use `--coordinated` for [coordinated inventory, demand and premium decisions](../docs/production_coordination.md). Compare `COORDINATED` and `ADAPTIVE` on the same cash and supply shocks. The former has its own `COORDINATED_CONTROL` without premiums. The read-only `insurance/coordination` endpoint separately evaluates proposed orders against the approved liquidity budgets.

Use `--redistribute --insurance-months 60 --seed 42` to compare [prepaid inventory and supplier substitution](../docs/redistribution.md). Set `--storage-cost`, `--transfer-price`, `--freight`, `--initial-stock`, `--neighbors` and `--loss-limit` to test other costs, opening stocks, compatibility and individual limits. The private `POST …/insurance/redistribution` preview uses a separate offer and compatibility list and never posts transactions.

Use `--share-gains --insurance-months 60 --seed 42` for [temporary loss compensation and purchasing power](../docs/gain_sharing.md). Vary `--pool-bps`, `--protect-bps` and `--reserve-lots`. Pass `sharing` at the root of the redistribution preview or under `routing` in joint stress. Omitting it preserves previous reports. This preview posts no transfers.

Use `--balance-gains --insurance-months 12 --seed 102` for the [adaptive compensation reserve](../docs/adaptive_sharing.md). The controls are `--sharing-window`, `--insurance-share-bps` and `--priority-bps`. Pass `sharing.adaptive` in a preview or `routing.sharing.adaptive` in joint stress. Compare `BALANCED` with `SHARED` and check `objections` against `LOCAL`. The reported premium already includes the insurance share of the new collection.

Use `--track-demand --quiet-every 4 --wait-months 0 --recovery-months 3 --reserve-cost-bps 100 --insurance-months 60 --seed 42` to reproduce [order recovery](../docs/deferred_demand.md). Pass `demand` at the top level of joint stress. The ten paths track buyer deadlines and reserve opportunity cost. Only the recovery pair can fill excess demand using spare capacity. Compare deliveries with `BALANCED` to measure the change in total output.

Add `--prioritize-orders --urgent-lots 1 --new-order-bps 5000 --wait-cost-bps 750` to run [priority scenarios](../docs/order_priority.md). The API equivalent is `demand.priority`. Compare `GUARDED` against `PRIORITY` and `RECOVERY` against `BALANCED` for each premium regime. The 14 paths report immediate service, first orders, displacement by buyer and month, and net delivery value. The optional `--first-months`, `--urgent-by-buyer` and `--buyer-waits` take 12 integers each.

Use `--forecast-demand --insurance-months 60 --seed 301 --quiet-every 4 --wait-months 0 --recovery-months 3` for [demand forecasting and capacity reservations](../docs/demand_forecast.md). Supply `demand.priority.forecast` in joint stress. Compare `RESERVED` with `FORECAST` to isolate older orders from ordinary replacements. Run `scripts/demand_forecast_trials.py` to verify the paired schedules.
The `--loss-coverage` option compares [three loss allocation rules](../docs/loss_coverage.md)
on the same cases and two follow-up shocks. Each run uses `--members` draws.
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
