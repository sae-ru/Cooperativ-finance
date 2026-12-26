from dataclasses import replace
from decimal import Decimal
from itertools import permutations
from random import Random
from typing import Any

import pytest

from cooperative_clearing.modules.clearing.domain.engine import (
    ClearingInput,
    ClearingInputEntry,
    ClearingPolicyParameters,
    RoundingMode,
    SettlementBasis,
    calculate_clearing,
    clearing_input_payload,
    policy_parameters_payload,
    replay_clearing,
)
from cooperative_clearing.modules.clearing.domain.invariants import verify_allocations
from cooperative_clearing.modules.clearing.domain.verifier import verify_proof_payload
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.shared.domain.errors import DomainError


def policy() -> ClearingPolicyParameters:
    return ClearingPolicyParameters(
        policy_version=1,
        algorithm_id="LOCAL_NETTING",
        algorithm_version="1.1.0",
        decimal_scale=2,
        rounding_mode=RoundingMode.DOWN,
        minimum_operation=Decimal("0.01"),
        max_iterations=100,
        max_cycle_length=6,
    )


def entry(
    obligation_id: str,
    debtor: str,
    creditor: str,
    amount: str,
    **changes: Any,
) -> ClearingInputEntry:
    value = ClearingInputEntry(
        obligation_id=obligation_id,
        debtor_member_id=debtor,
        creditor_member_id=creditor,
        unit_id="unit-1",
        amount=Decimal(amount),
        obligation_version=1,
        liquidity_class="B",
    )
    return replace(value, **changes)


def test_bilateral_golden_vector_and_bounds() -> None:
    result = calculate_clearing(
        ClearingInput(
            "cycle-1",
            (
                entry("o-1", "anna", "boris", "70"),
                entry("o-2", "boris", "anna", "50"),
            ),
        ),
        policy(),
    )

    assert [item.cleared_amount for item in result.entries] == [Decimal("50"), Decimal("50")]
    assert [item.amount_after for item in result.entries] == [Decimal("20"), Decimal("0")]
    assert result.total_before == Decimal("120")
    assert result.total_cleared == Decimal("100")
    assert result.total_after == Decimal("20")
    assert result.allocations[0].path_kind == "BILATERAL"
    assert result.result_hash.startswith("sha256:")


def test_three_party_cycle_clears_only_common_amount() -> None:
    result = calculate_clearing(
        ClearingInput(
            "cycle-cycle",
            (
                entry("a-b", "a", "b", "12"),
                entry("b-c", "b", "c", "8"),
                entry("c-a", "c", "a", "10"),
            ),
        ),
        policy(),
    )

    assert {item.obligation_id: item.cleared_amount for item in result.entries} == {
        "a-b": Decimal("8"),
        "b-c": Decimal("8"),
        "c-a": Decimal("8"),
    }
    assert result.allocations[0].path_kind == "CYCLE"
    assert result.allocations[0].member_path == ("a", "b", "c", "a")


def test_exclusions_risk_limit_rounding_and_self_loop() -> None:
    result = calculate_clearing(
        ClearingInput(
            "cycle-exclusions",
            (
                entry("limited", "a", "b", "9.999", risk_limit=Decimal("4.567")),
                entry("reverse", "b", "a", "8"),
                entry("disputed", "c", "d", "3", disputed=True),
                entry("self", "e", "e", "2"),
            ),
        ),
        policy(),
    )

    by_id = {item.obligation_id: item for item in result.entries}
    assert by_id["limited"].cleared_amount == Decimal("4.56")
    assert by_id["reverse"].cleared_amount == Decimal("4.56")
    assert by_id["disputed"].exclusion_reason == "DISPUTED"
    assert by_id["self"].exclusion_reason == "SELF_OBLIGATION"
    assert result.warnings == ("RISK_LIMIT_APPLIED",)


@pytest.mark.parametrize(
    "changes",
    [
        {"disputed": True},
        {"frozen": True},
        {"eligible": False},
        {"exclusion_reason": "PENDING_FULFILLMENT"},
        {"disputed": True, "risk_limit": Decimal("1.50")},
        {"risk_limit": Decimal("0")},
        {"creditor_member_id": "a"},
    ],
)
def test_excluded_debt_is_untouched_even_with_a_counterparty(changes: dict[str, Any]) -> None:
    excluded = replace(entry("bad", "a", "b", "3"), **changes)
    items = (
        excluded,
        entry("reverse", "b", "a", "3"),
        entry("xy", "x", "y", "4"),
        entry("yx", "y", "x", "4"),
    )
    result = calculate_clearing(ClearingInput("excluded", items), policy())
    row = next(r for r in result.entries if r.obligation_id == "bad")
    assert row.inclusion_status == "EXCLUDED"
    assert row.cleared_amount == 0
    assert row.amount_after == row.amount_before == Decimal("3")
    assert row.allocations == ()
    assert result.total_cleared == 8


@pytest.mark.parametrize("minimum, first", [("0.10", "0.01"), ("0", "3")])
def test_small_or_exhausted_edge_does_not_hide_another_pair(minimum: str, first: str) -> None:
    items = (
        entry("ab1", "a", "b", first),
        entry("ab2", "a", "b", "10"),
        entry("ba", "b", "a", "10"),
    )
    params = replace(policy(), minimum_operation=Decimal(minimum))
    result = calculate_clearing(ClearingInput("pairs", items), params)
    assert result.total_cleared == 20


def test_liquidity_precedes_identifier_and_small_residue_cannot_block_cycle() -> None:
    source = (
        entry("0", "a", "b", "0.001"),
        entry("1", "a", "b", "8", liquidity_class="D"),
        entry("2", "a", "b", "8", liquidity_class="A"),
        entry("bc", "b", "c", "8"),
        entry("ca", "c", "a", "8"),
    )
    result = calculate_clearing(
        ClearingInput("cycle", source), replace(policy(), minimum_operation=Decimal(0))
    )
    assert result.total_cleared == 24
    assert result.allocations[0].obligation_path == ("2", "bc", "ca")


def test_exact_arithmetic_at_database_precision() -> None:
    amount = "12345678901234567890123456.123456789012"
    source = (entry("ab", "a", "b", amount), entry("ba", "b", "a", amount))
    result = calculate_clearing(ClearingInput("large", source), replace(policy(), decimal_scale=12))
    assert result.total_cleared == Decimal("24691357802469135780246912.246913578024")
    assert result.total_after == 0


def test_purchase_accepted_in_parts_net_of_payments_and_previous_clearing() -> None:
    basis = SettlementBasis(
        "supply",
        3,
        "terms",
        Decimal(100),
        Decimal(2),
        Decimal(200),
        Decimal(20),
        Decimal(10),
        (("first", Decimal(40)), ("second", Decimal(30))),
    )
    assert basis.balance(2) == 110
    purchase = entry("ab", "a", "b", "110", settlement_basis=basis, risk_limit=Decimal(80))
    others = (entry("bc", "b", "c", "90"), entry("ca", "c", "a", "60"))
    source = ClearingInput("purchase", (purchase, *others))
    result = calculate_clearing(source, policy())
    verify_allocations(source, policy(), result)
    assert result.total_before == 260 and result.total_cleared == 180 and result.total_after == 80
    assert [row.amount_after for row in result.entries] == [50, 30, 0]
    assert [row.cleared_amount for row in result.entries] == [60, 60, 60]
    for blocked in (replace(purchase, disputed=True), replace(purchase, partial_allowed=False)):
        snapshot = replace(source, entries=(blocked, *others))
        plan = calculate_clearing(snapshot, policy())
        verify_allocations(snapshot, policy(), plan)
        assert plan.total_after == 260 and not plan.allocations
    for invalid in (
        replace(basis, receipts=(("first", Decimal(40)), ("first", Decimal(30)))),
        replace(basis, paid=Decimal(131)),
        replace(basis, receipts=(("first", Decimal(101)),)),
        replace(basis, previous=Decimal(0)),
        replace(basis, unit_price=Decimal("NaN")),
    ):
        with pytest.raises(DomainError, match="SETTLEMENT_BASIS_INVALID"):
            calculate_clearing(
                replace(source, entries=(replace(purchase, settlement_basis=invalid), *others)),
                policy(),
            )


def test_unaccepted_purchase_and_cumulative_rounding() -> None:
    basis = SettlementBasis(
        "supply",
        1,
        "terms",
        Decimal(2),
        Decimal("0.009"),
        Decimal(1),
        Decimal(0),
        Decimal(0),
        (),
    )
    purchase = entry(
        "ab",
        "a",
        "b",
        "0",
        settlement_basis=basis,
        eligible=False,
        exclusion_reason="NO_ACCEPTED_BALANCE",
    )
    source = ClearingInput("order", (purchase, entry("ba", "b", "a", "1")))
    result = calculate_clearing(source, policy())
    verify_allocations(source, policy(), result)
    assert result.total_cleared == 0
    assert replace(basis, receipts=(("one", Decimal(1)),)).balance(2) == 0
    assert replace(basis, receipts=(("one", Decimal(1)), ("two", Decimal(1)))).balance(
        2
    ) == Decimal("0.01")


def test_result_is_permutation_invariant() -> None:
    source = (
        entry("a-b", "a", "b", "7"),
        entry("b-a", "b", "a", "2"),
        entry("b-c", "b", "c", "5"),
        entry("c-a", "c", "a", "5"),
    )
    hashes = {
        calculate_clearing(ClearingInput("cycle-order", tuple(items)), policy()).result_hash
        for items in permutations(source)
    }
    assert len(hashes) == 1


def test_conservation_for_each_member_and_unit() -> None:
    source = (
        entry("a-b", "a", "b", "20"),
        entry("b-a", "b", "a", "5"),
        entry("b-c", "b", "c", "9"),
        entry("c-a", "c", "a", "7"),
    )
    result = calculate_clearing(ClearingInput("cycle-conservation", source), policy())
    changes: dict[tuple[str, str], Decimal] = {}
    for item in result.entries:
        debtor = item.debtor_member_id, item.unit_id
        creditor = item.creditor_member_id, item.unit_id
        changes[debtor] = changes.get(debtor, Decimal(0)) - item.cleared_amount
        changes[creditor] = changes.get(creditor, Decimal(0)) + item.cleared_amount
    assert all(delta == 0 for delta in changes.values())
    assert all(Decimal(0) <= item.cleared_amount <= item.amount_before for item in result.entries)


def test_proof_verifier_recalculates_and_rejects_tampering() -> None:
    source = (
        entry("o-1", "a", "b", "11"),
        entry("o-2", "b", "a", "6"),
    )
    clearing_input = ClearingInput("cycle-proof", source)
    result = calculate_clearing(clearing_input, policy())
    proof: dict[str, object] = {
        "cycle_id": "cycle-proof",
        "input_hash": result.input_hash,
        "parameters_hash": result.parameters_hash,
        "result_hash": result.result_hash,
        "input": clearing_input_payload(
            "cycle-proof",
            tuple(
                sorted(
                    source,
                    key=lambda item: (
                        item.unit_id,
                        item.liquidity_class,
                        item.debtor_member_id,
                        item.creditor_member_id,
                        item.obligation_id,
                    ),
                )
            ),
        ),
        "parameters": policy_parameters_payload(policy()),
        "result": result.payload(),
    }
    proof["proof_hash"] = payload_hash(proof)
    assert verify_proof_payload(proof)["valid"] is True

    tampered = {**proof, "result_hash": "sha256:" + "0" * 64}
    with pytest.raises(DomainError) as raised:
        verify_proof_payload(tampered)
    assert raised.value.code == "PROOF_HASH_MISMATCH"


def test_duplicate_obligation_and_unsupported_algorithm_are_rejected() -> None:
    duplicate = entry("same", "a", "b", "1")
    with pytest.raises(DomainError, match="DUPLICATE_OBLIGATION"):
        calculate_clearing(ClearingInput("cycle", (duplicate, duplicate)), policy())
    with pytest.raises(DomainError, match="ALGORITHM_VERSION_UNSUPPORTED"):
        calculate_clearing(
            ClearingInput("cycle", (duplicate,)),
            replace(policy(), algorithm_version="2.0.0"),
        )


@pytest.mark.parametrize("disputed", [False, True])
def test_historical_replay_is_distinct_from_economic_validity(disputed: bool) -> None:
    params = replace(policy(), algorithm_version="1.0.0")
    source = ClearingInput(
        "legacy", (entry("bad" if disputed else "ok", "a", "b", "3", disputed=disputed),)
    )
    with pytest.raises(DomainError, match="ALGORITHM_VERSION_RETIRED"):
        calculate_clearing(source, params)
    historical = replay_clearing(source, params)
    # Golden hashes produced by revision 3cd80e3 before changing the algorithm.
    assert historical.result_hash == (
        "sha256:89580349c3fff4b62cf6d2a4f25e350944025d971de703c5b3298b23e2d4e581"
        if disputed
        else "sha256:77efcc7fac2836351c6ce091fbb0acf982ba3caf4078af6727aa5ef3e10b522c"
    )
    proof: dict[str, object] = {
        "cycle_id": source.cycle_id,
        "input_hash": historical.input_hash,
        "parameters_hash": historical.parameters_hash,
        "result_hash": historical.result_hash,
        "input": clearing_input_payload(source.cycle_id, source.entries),
        "parameters": policy_parameters_payload(params),
        "result": historical.payload(),
    }
    proof["proof_hash"] = payload_hash(proof)
    if disputed:
        with pytest.raises(DomainError, match="CLEARING_ALLOCATION_MISMATCH"):
            verify_proof_payload(proof)
    else:
        assert verify_proof_payload(proof)["valid"] is True


def test_independent_check_rejects_invalid_balanced_plans() -> None:
    ab, ba = entry("ab", "a", "b", "5"), entry("ba", "b", "a", "5")
    source = ClearingInput("example", (ab, ba))
    result = calculate_clearing(source, policy())
    verify_allocations(source, policy(), result)
    for modified in (
        replace(ab, frozen=True),
        replace(ab, risk_limit=Decimal(4)),
        replace(ab, unit_id="unit-2"),
        replace(ab, obligation_version=2),
    ):
        with pytest.raises(DomainError):
            verify_allocations(replace(source, entries=(modified, ba)), policy(), result)
    broken = replace(result.allocations[0], member_path=("a", "b", "c"))
    for bad in (
        replace(result, allocations=(broken,)),
        replace(result, entries=result.entries[1:]),
        replace(result, total_after=Decimal("3")),
        replace(result, allocations=(), iteration_count=0),
    ):
        with pytest.raises(DomainError):
            verify_allocations(source, policy(), bad)


def test_seeded_property_matrix_is_bounded_conservative_and_stable() -> None:
    for seed in range(200):
        random = Random(seed)
        members = tuple(f"member-{index}" for index in range(random.randint(2, 8)))
        source = tuple(
            entry(
                f"seed-{seed}-obligation-{index}",
                random.choice(members),
                random.choice(members),
                str(Decimal(random.randint(1, 100_000)) / Decimal(100)),
                risk_limit=(
                    Decimal(random.randint(0, 100_000)) / Decimal(100)
                    if random.randrange(4) == 0
                    else None
                ),
                disputed=random.randrange(17) == 0,
                eligible=random.randrange(19) != 0,
                liquidity_class=random.choice(("A", "B", "C", "D")),
            )
            for index in range(random.randint(1, 24))
        )
        shuffled = list(source)
        random.shuffle(shuffled)

        first = calculate_clearing(
            ClearingInput(f"property-{seed}", source),
            replace(policy(), max_iterations=10_000),
        )
        reverse = calculate_clearing(
            ClearingInput(f"property-{seed}", tuple(reversed(source))),
            replace(policy(), max_iterations=10_000),
        )
        randomized = calculate_clearing(
            ClearingInput(f"property-{seed}", tuple(shuffled)),
            replace(policy(), max_iterations=10_000),
        )

        verify_allocations(
            ClearingInput(f"property-{seed}", source),
            replace(policy(), max_iterations=10_000),
            first,
        )
        assert first.result_hash == reverse.result_hash == randomized.result_hash
        assert first.total_before == sum((item.amount_before for item in first.entries), Decimal(0))
        assert first.total_cleared == sum(
            (item.cleared_amount for item in first.entries), Decimal(0)
        )
        assert first.total_after == sum((item.amount_after for item in first.entries), Decimal(0))
        assert all(
            item.amount_before == item.cleared_amount + item.amount_after
            and Decimal(0) <= item.cleared_amount <= item.amount_before
            for item in first.entries
        )

        member_changes: dict[tuple[str, str], Decimal] = {}
        for item in first.entries:
            assert item.cleared_amount == sum(a.amount for a in item.allocations)
            debtor = item.debtor_member_id, item.unit_id
            creditor = item.creditor_member_id, item.unit_id
            member_changes[debtor] = member_changes.get(debtor, Decimal(0)) - item.cleared_amount
            member_changes[creditor] = (
                member_changes.get(creditor, Decimal(0)) + item.cleared_amount
            )
        assert all(delta == 0 for delta in member_changes.values())
