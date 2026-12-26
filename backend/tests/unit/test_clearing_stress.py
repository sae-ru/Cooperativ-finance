"""Economic, algorithmic and performance regressions on generated data only."""

import json
import os
import subprocess
import sys
from dataclasses import replace
from random import Random
from unittest.mock import patch

import pytest

from cooperative_clearing import cli
from cooperative_clearing.modules.clearing.domain import engine
from cooperative_clearing.modules.clearing.domain.engine import ClearingInput
from cooperative_clearing.modules.clearing.stress.benchmark import (
    checked_plan,
    entry,
    exhaustive,
    load_test,
)
from cooperative_clearing.modules.clearing.stress.comparison import compare
from cooperative_clearing.modules.clearing.stress.ledger import Ledger
from cooperative_clearing.modules.clearing.stress.market import Offer, Scenario, generate
from cooperative_clearing.modules.clearing.stress.simulation import (
    InvalidStressParameters,
    run_stress,
)


def test_balanced_subset_oracle_and_unchanged_engine_digest() -> None:
    report = exhaustive()
    assert report["networks"] == 4096
    assert report["gap_counts"] == {"0": 2948, "1": 932, "2": 216}
    assert (report["volume"], report["maximum"]) == (13804, 15168)
    # Digest from the original 1.1.0 engine before pruning sources and sinks.
    assert report["results_hash"] == (
        "sha256:f8139010f3e02dac8da216ae576a26bba5aeb6bb32d04e4c51e2aefdb5e6d43c"
    )


def test_pruning_matches_full_search_with_limits_and_parallel_claims() -> None:
    rng = Random(724)
    for index in range(100):
        rows = tuple(
            replace(
                entry(
                    str(i),
                    rng.choice("ABCDE"),
                    rng.choice("BCDEF"),
                    rng.randint(1, 5),
                    cap=rng.randint(0, 6),
                ),
                partial_allowed=rng.choice((True, False)),
                disputed=rng.randrange(10) == 0,
                liquidity_class=rng.choice(("B", "D")),
            )
            for i in range(28)
        )
        source = ClearingInput(str(index), rows)
        pruned = checked_plan(source)
        with patch.object(
            engine,
            "_cycle_candidates",
            lambda items, *_: tuple(item.obligation_id for item in items),
        ):
            assert pruned == checked_plan(source)


def test_ten_thousand_mixed_and_layered_rows() -> None:
    mixed = load_test()
    assert mixed["rows"] == 10_000 and mixed["allocations"] == 4000
    assert mixed["result_hash"] == (
        "sha256:67ef964924bdf693e005dc1e1bce18fb1300a2a77081aa88ed043c09bc9f3bc4"
    )
    with patch.object(engine, "_first_cycle", side_effect=AssertionError("Unnecessary DFS")):
        dag = load_test(one_way=True)
    assert dag["residual"] == 100_000 and dag["cleared"] == 0


def test_same_snapshot_bounds_separate_market_structure_and_choice() -> None:
    source = ClearingInput(
        "test", tuple(entry(edge, edge[0], edge[1], 1) for edge in ("AB", "AC", "BC", "CA", "CD"))
    )
    plan = checked_plan(source)
    data = compare(source, plan, {"AB"}, dict.fromkeys("ABCD", 0))
    assert plan.total_cleared == 2
    assert data["best_feasible"] == data["upper_bound"] == 3
    assert data["improvement_at_least"] == 1
    assert data["unavoidable_at_least"] == 2
    assert data["without_return_path"] == 1
    assert data["unresolved"] == 0
    assert data["long_cycles_first"] == {
        "cleared": 3,
        "remaining": 2,
        "prior_remaining": 0,
        "largest_claims": 1,
        "funding_gap": 2,
    }


def test_comparison_honors_limit_block_and_cycle_length() -> None:
    ring = tuple(entry(k, k[0], k[1], 5) for k in ("AB", "BC", "CD", "DE", "EA"))
    source = ClearingInput(
        "limits",
        (
            *ring,
            entry("A-B", "A", "B", 4),
            entry("B-A", "B", "A", 7, cap=2),
            entry("D-C", "D", "C", 8, frozen=True),
        ),
    )
    data = compare(source, checked_plan(source), set(), dict.fromkeys("ABCDE", 9))
    assert data["eligible"] == 31
    assert data["best_feasible"] == data["upper_bound"] == 4
    assert data["without_return_path"] == 20
    invalid = ClearingInput("different-unit", (replace(ring[0], unit_id="other"),))
    with pytest.raises(ValueError, match="Unsupported"):
        compare(invalid, checked_plan(invalid), set(), {})


def trade(key: str, week: int, buyer: str, supplier: str, amount: int) -> Offer:
    return Offer(key, week, buyer, supplier, "grain", amount)


def test_cash_is_conserved_and_not_reused_before_the_next_cutoff() -> None:
    book = Ledger(["A", "B", "C"], income=0)
    first = trade("old", 1, "A", "B", 100)
    book.admit([first, trade("z", 1, "B", "C", 170)])
    settlement = book.settle(1, book.budget(False), set())
    assert settlement.funding_gap == 70
    assert book.cash == {"A": 0, "B": 100, "C": 200}
    with pytest.raises(ValueError, match="Invalid claim"):
        book.admit([first])
    book.admit([trade("a", 2, "B", "C", 50)])
    book.settle(2, book.budget(False), set())
    assert list(book.open) == ["a"] and book.open["a"].balance == 20
    assert book.issued == 320 and book.late_contracts == 2
    book.settle(3, book.budget(False), set())
    assert book.late_contracts == 2 and book.issued == 320


def test_payment_stop_is_not_a_cash_shortage_or_writeoff() -> None:
    book = Ledger(["A", "B"], income=0)
    book.admit([trade("1", 1, "A", "B", 50), trade("2", 1, "B", "A", 50)])
    blocked = {"A"}
    plan = checked_plan(book.snapshot(1, blocked, None))
    result = book.settle(1, book.budget(False), blocked, plan)
    assert result.blocked == 50 and result.funding_gap == 0
    assert book.cleared == 0 and book.paid == 50 and book.late_contracts == 1
    book.settle(2, book.budget(False), set())
    assert not book.open and book.paid == 100 and book.late_contracts == 1


def test_deferred_partial_netting_counts_each_contract_once() -> None:
    book = Ledger(["A", "B"], income=0)
    book.admit([trade("1", 1, "A", "B", 50), trade("2", 1, "B", "A", 50)])
    for week in (1, 2):
        plan = checked_plan(book.snapshot(week, set(), 25))
        book.settle(week, {"A": 0, "B": 0}, set(), plan)
    assert book.closed_by_clearing == 2
    assert book.issued == book.cleared == 100 and book.paid == 0
    assert book.late_contracts == 2 and not book.open


def test_market_repeats_the_same_needs_and_respects_substitutions() -> None:
    categories, tape = generate(9, 53, 27)
    assert (categories, tape) == generate(9, 53, 27)
    assert tape != generate(10, 53, 27)[1]
    matched = Scenario("matched", market="matched")
    for batch in tape:
        for original in batch:
            item = matched.offer(original, categories)
            assert item.buyer != item.supplier
            assert categories[item.supplier] == original.category
            assert replace(item, supplier=original.supplier) == original


@pytest.mark.parametrize(
    "seed,members,weeks",
    [(-1, 100, 27), (2**32, 100, 27), (0, 49, 27), (1, 201, 28), (1, 60, 26), (1, 60, 53)],
)
def test_invalid_market_size(seed: int, members: int, weeks: int) -> None:
    with pytest.raises(InvalidStressParameters):
        run_stress(seed=seed, members=members, weeks=weeks)


def test_stress_cli_import_does_not_initialize_web_app_or_parse_node_settings() -> None:
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            "from cooperative_clearing.cli import main; main()",
            "stress-clearing",
            "--members",
            "49",
        ],
        env={**os.environ, "COOP_DATABASE_PORT": "invalid"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert process.returncode == 2
    assert "50..200 members" in process.stderr


def test_offline_command_no_settings_and_weekly_reconciliation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["coopctl", "stress-clearing", "--members", "50", "--weekly"])
    with patch.object(cli, "Settings", side_effect=AssertionError("No node settings")):
        cli.main()
    data = json.loads(capsys.readouterr().out)
    assert data["synthetic_only"] and len(data["comparisons"]) == 2
    cases = {s["name"]: s for s in data["scenarios"]}
    assert len(cases) == 14
    assert cases["baseline"]["orders_hash"] == cases["no_inflow"]["orders_hash"]
    assert cases["combined"]["orders_hash"] == cases["offset_cap"]["orders_hash"]
    assert cases["combined"]["issued"] == cases["matched"]["issued"]
    assert cases["credit_brake"]["issued"] < cases["combined"]["issued"]
    assert cases["group_default"]["week_10_blocked"] == cases["group_pause"]["week_10_blocked"]
    assert cases["one_way"]["cleared"] == 0
    assert cases["one_way"]["peak_gap"] == cases["one_way"]["cash_only_peak_gap"]
    assert cases["group_default"]["weekly"][:13] == cases["group_pause"]["weekly"][:13]
    assert cases["group_default"]["weekly"][13]["blocked"] > 0
    assert cases["group_pause"]["weekly"][13]["blocked"] == 0
    for comparison in data["comparisons"]:
        cutoff = cases["baseline"]["weekly"][comparison["week"] - 1]
        assert comparison["engine"]["funding_gap"] == cutoff["funding_gap"]
        assert comparison["result_hash"] == cutoff["result_hash"]
    for case in cases.values():
        balance = 0
        for w in case["weekly"]:
            balance += w["accepted"] - w["cleared"] - w["paid"]
            assert balance == w["arrears"] == w["funding_gap"] + w["blocked"]
        assert case["issued"] + case["declined"] == cases["baseline"]["issued"]
        assert case["cleared"] + case["paid"] + balance == case["issued"]
        assert balance == case["end_arrears"]
        assert case["closed_only_by_clearing"] <= case["closed"] <= case["contracts"]
        assert case["ever_late"] <= case["contracts"]
        assert len(case["weekly"]) == 27
