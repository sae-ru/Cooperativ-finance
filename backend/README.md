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
coopctl export-openapi --output /tmp/openapi.json
```

The [clearing stress suite](../docs/clearing_stress.md) runs on synthetic inputs
without node settings, database access or signing keys.
The `--dependencies` option compares supplier choices under [single-payer
interruptions](../docs/payment_dependencies.md) over weeks 10–13. The `--liquidity` option adds [matched order and funding trials](../docs/liquidity_limits.md).
Use `--reserve` for [joint defaults](../docs/collective_reserve.md) and `--recovery` for [three successive shocks, payout caps and fund replenishment](../docs/adaptive_reserve.md).
Use `--distress` to [carry personal cash and unpaid principal](../docs/prolonged_distress.md) through an extended payment stop and a relapse during replenishment.
