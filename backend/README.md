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

Use `--adapt-forecast --insurance-months 12 --demand-shock 5 4 0 12 --booking-bps 5 --rush-bps 100` for [demand shifts and capacity costs](../docs/forecast_errors.md). Repeat `--demand-shock START MONTHS LOTS LINES` for disjoint periods. The API accepts `demand.shocks` and `demand.priority.forecast.revision`. `forecast_stress` compares the same funded order recovery plan under a fixed window, the issued prediction and hindsight. Run `scripts/forecast_error_trials.py` for paired stress scenarios.

Use `--auto-forecast --insurance-months 24 --demand-shock 9 8 1 12` to [select a forecast and price capacity per line](../docs/forecast_selection.md). The API switch is `demand.priority.forecast.revision.selection: {}`. Inspect `forecast_stress.selection.timeline` for decisions made before arrivals, `next_month` for the next booking and `manual` for the matched stage 28 result. Run `PYTHONPATH=backend/src python scripts/forecast_selection_trials.py evidence/forecast-selection-v1` from the repository root.

Use `--stable-forecast --insurance-months 24 --capacity-outage 17 3 1 6 0` for [guarded switching and limited rush capacity](../docs/forecast_stability.md). Each repeatable outage specifies the start month, duration, first line, line count and remaining flexible slots per line. Set `--window-only` to lock the model while retaining dynamic booking. The API accepts `demand.priority.forecast.revision.selection.stability`. Inspect `forecast_stress.selection.stability` and `forecast_stress.issued.physical`. Run `PYTHONPATH=backend/src python scripts/forecast_stability_trials.py evidence/forecast-stability-v1` to reproduce the comparison.

Add `--production-contingency --equipment-warning 12 3 1 4 0 --equipment-incident 12 3 1 6 0 --rush-budget 1` to [simulate a shared equipment failure](../docs/production_incidents.md). Both repeatable events take a start month, duration, first line, line count and working slots per line, including booked slots. Only the warning and previous observations can inform backup assignments. Each producer prepays rush slots from its available cash. Compare the issued plan with reactive substitution, a zero budget, external funding and intact equipment under `joint_crisis.forecast_stress.contingency`.

Use `--economic-backups --infrastructure-group 10000 1 2 3 4 5 6 --infrastructure-incident 1 12 3 0 --advance-units 3 --refund-every 3 --booking-buyer-bps 4000` to [compare backup suppliers and booking costs](../docs/backup_economics.md). Groups may overlap. Only past reference months and current warnings inform the assignments. The trial tracks invoices, whole-unit payments, fractional balances and refunds per payer. Run `PYTHONPATH=backend/src python scripts/backup_economics_trials.py evidence/backup-economics-v1` from the repository root to reproduce the comparisons.

Use `--prepaid-booking` for [closed-month calibration and prepaid seats](../docs/booking_funding.md). No sponsor is assumed. Repeat `--maker-pledge LINE MONTHLY LIMIT START THROUGH` or `--buyer-pledge LINE MONTHLY LIMIT START THROUGH` for willing accounts. Grants are non-repayable and considered in argument order. Run `PYTHONPATH=backend/src python scripts/booking_funding_trials.py evidence/booking-funding-v1` from the repository root, then repeat with `--pledge-stress` to compare consent periods.

Add `--booking-reserve` for the [voluntary booking reserve](../docs/booking_reserve.md). Repeat `--maker-deposit LINE MONTHLY LIMIT START THROUGH` or `--buyer-deposit` for separate, non-repayable contributions. Use `--booking-hold START MONTHS BPS` to restrict funds at booking time. Run `PYTHONPATH=backend/src python scripts/booking_reserve_trials.py evidence/booking-reserve-v1` from the project root. Repeat with `--sensitivity` and `--scarcity` to compare queues and replay the first payout cancellation.

Run `PYTHONPATH=backend/src python docs/examples/booking_lesson.py` from the repository root with backend dependencies installed. This [standalone check](../docs/booking_reference.md#как-проверить-пример-без-узла) reads the [same JSON](../docs/examples/booking-reserve.json) as the joint-stress endpoint and reconciles each monthly balance. It does not need a database, credentials or a live server. Expect 507 batches, a closing balance of 4.08 and a `LOCAL` recommendation.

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
