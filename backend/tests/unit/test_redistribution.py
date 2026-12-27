"""Residual supply must be authorized, funded and beneficial within personal limits."""

from cooperative_clearing.modules.risk.domain.redistribution import (
    Job,
    Link,
    Position,
    Terms,
    optimize,
)

TERMS = Terms(price=10, raw=4, wage=2, storage=1, freight=1, transfer=2)


def test_release_requires_consent_and_counts_the_owners_loss_after_storage_savings() -> None:
    positions = {
        "owner": Position(0, owned=2, release=2),
        "seller": Position(12),
        "buyer": Position(20),
    }
    jobs = [Job("seller", "buyer", 2)]
    link = Link("owner", "seller", True, False)
    assert not optimize(TERMS, positions, jobs, 0, []).filled
    local = optimize(TERMS, positions, jobs, 0, [link])
    assert not local.filled and local.changes["owner"].unpaid == 2
    positions["owner"] = Position(0, owned=2, release=2, limit=1)
    result = optimize(TERMS, positions, jobs, 0, [link])
    assert result.filled == 1 and result.optimal
    owner = result.changes["owner"]
    assert (owner.received, owner.owned, owner.delta, owner.loss, owner.unpaid) == (2, 1, -1, 1, 1)
    assert result.changes["seller"].spent == 5 and result.changes["seller"].delta == 5
    assert result.changes["buyer"].delta == 0 and result.changes["buyer"].spent == 10
    assert result.storage == 1 and result.freight == 1
    positions["owner"] = Position(20, owned=2, release=0, limit=10)
    assert not optimize(TERMS, positions, jobs, 0, [link]).filled


def test_augmenting_path_beats_first_choice_and_respects_compatibility_and_capacity() -> None:
    people = {s: Position(20, owned=1, release=1, capacity=1) for s in ("a", "b")}
    people.update({"p": Position(0), "q": Position(0), "c": Position(20)})
    jobs = [Job("p", "c", 1), Job("q", "c", 1)]
    links = [Link("a", "p", False, True), Link("a", "q", False, True), Link("b", "p", False, True)]
    result = optimize(TERMS, people, jobs, 0, links)
    assert result.filled == result.replaced == 2 and result.optimal
    assert {(x.source, x.producer) for x in result.moves} == {("b", "p"), ("a", "q")}
    assert result == optimize(TERMS, people, jobs[::-1], 0, links[::-1])
    assert result.changes["a"].spent == 3 and result.changes["a"].delta == 4
    assert result.changes["c"].spent == 20
    assert optimize(TERMS, people, jobs, 0, links[:2]).filled == 1
    limited = optimize(TERMS, people, jobs, 0, links, search=1)
    assert not limited.optimal and limited.filled <= 2


def test_replacement_can_buy_spot_but_cannot_borrow_or_sell_back_to_itself() -> None:
    people = {"a": Position(7, capacity=4), "p": Position(0), "c": Position(50, capacity=3)}
    result = optimize(
        TERMS,
        people,
        [Job("p", "c", 4)],
        3,
        [Link("a", "p", False, True), Link("c", "p", False, True)],
    )
    assert result.filled == 1 and result.spot == 1
    assert result.changes["a"].spent == 7 and result.changes["a"].received == 10
    assert result.changes["a"].delta == 3
    # One person buying and selling still has only one opening balance.
    people.update({"b": Position(9, capacity=2), "q": Position(0)})
    result = optimize(
        TERMS,
        people,
        [Job("p", "c", 2), Job("q", "a", 2)],
        3,
        [Link("a", "p", False, True), Link("b", "q", False, True)],
    )
    assert result.filled == 1


def test_losses_are_shared_by_no_one_and_summed_across_orders() -> None:
    people = {
        "a": Position(0, owned=3, release=3, limit=2),
        "p": Position(50),
        "q": Position(50),
        "c": Position(50),
    }
    jobs = [Job("p", "c", 2), Job("q", "c", 1)]
    links = [Link("a", "p", True, False), Link("a", "q", True, False)]
    result = optimize(TERMS, people, jobs, 0, links)
    assert result.filled == 2 and result.changes["a"].loss == 2
    unrestricted = optimize(TERMS, people, jobs, 0, links, enforce=False)
    assert unrestricted.filled == 3 and unrestricted.changes["a"].loss == 3
    # With equal volume the lossless route has priority over the cheaper purchase.
    people["a"] = Position(20, owned=3, release=3, capacity=3, limit=3)
    result = optimize(TERMS, people, jobs, 0, [Link("a", j.producer, True, True) for j in jobs])
    assert result.replaced == 3 and result.changes["a"].loss == 0


def test_no_costly_route_is_forced_when_total_benefit_is_negative() -> None:
    terms = Terms(10, 4, 2, 1, 9, 4)
    result = optimize(
        terms,
        {"s": Position(20, 1, 1, 1, 50), "p": Position(20, limit=50), "b": Position(20)},
        [Job("p", "b", 1)],
        1,
        [Link("s", "p", True, True)],
    )
    assert not result.filled and result.storage == 1 and result.changes["s"].paid == 1


def test_routing_uses_identical_opening_assets_and_observes_limits_across_months() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    spec = JointExperiment.model_validate({"months": 24, "routing": {}})
    report = compare_joint(spec)
    assert [t.mode for t in report.trials[1::2]] == ["LOCAL", "OPEN", "SAFE"]
    assert report.recommended in ("SAFE", "LOCAL")
    baseline, open_case, safe = report.trials[1::2]
    assert spec.routing and baseline.audit and safe.audit and open_case.audit
    assert safe.audit.worst_loss <= spec.routing.loss_limit
    assert safe.audit.breaches == 0 or report.recommended == "LOCAL"
    assert len(safe.audit.members) == 24
    assert all(t.loss == safe.loss for t in report.trials)
    for t in report.trials:
        assert t.audit
        inventory = 12 * spec.routing.initial
        combined = 12 * (spec.cash + spec.wallet) - inventory * 4
        debt = 0
        for r in t.timeline:
            m = r.routing
            assert m and r.coordination
            inventory += r.delivered - r.produced
            assert inventory == r.stock + r.coordination.owned
            assert m.storage == spec.routing.storage_cost * r.coordination.owned
            debt += m.storage - m.paid
            assert m.debt == debt >= 0
            combined += r.income - r.premium - r.rebuilt - m.paid - m.freight
            combined -= 4 * (r.produced - r.coordination.used + r.coordination.bought)
            assert combined == r.wallet + r.cash
            assert r.produced + r.buy_gap + r.finance_gap + r.material_gap == 36
            assert r.joint == bool(r.buy_gap and r.material_gap and r.unpaid)
            if t.mode.startswith("LOCAL"):
                assert m.transferred == m.replaced == 0
        assert t.audit.unfinished == sum(
            1 for r in t.timeline if r.routing and not r.routing.optimal
        )
    assert baseline.audit.breaches == 0
    assert safe.audit.transferred + safe.audit.replaced > 0


def test_no_compatibility_no_change_including_carry_costs() -> None:
    import pytest
    from pydantic import ValidationError

    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    spec = JointExperiment.model_validate({"months": 12, "routing": {"neighbors": 0}})
    report = compare_joint(spec)
    a, b, c = report.trials[1::2]
    assert a.timeline == b.timeline == c.timeline
    for invalid in [{"neighbors": 12}, {"loss_limit": -1}, {"initial": 4}, {"freight": True}]:
        with pytest.raises(ValidationError):
            JointExperiment.model_validate({"routing": invalid})
    with pytest.raises(ValidationError):
        JointExperiment.model_validate({"cash": 0, "routing": {"initial": 1}})


def test_local_and_substituted_orders_share_the_same_physical_line() -> None:
    people = {
        "a": Position(20, capacity=1, line_capacity=1),
        "b": Position(0, owned=1, release=1, limit=1),
        "p": Position(0),
        "c": Position(20),
    }
    result = optimize(
        TERMS,
        people,
        [Job("a", "c", 1), Job("p", "c", 1)],
        1,
        [Link("b", "a", True, False), Link("a", "p", False, True)],
    )
    assert result.filled == result.replaced == 1


def test_matched_transfer_can_hurt_other_members_later_and_fees_do_not_vanish() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    for limit in (0, 1):
        report = compare_joint(
            JointExperiment.model_validate(
                {"months": 24, "seed": 39, "routing": {"substitute": False, "loss_limit": limit}}
            )
        )
        baseline, alternative, safe = report.trials[1::2]
        assert alternative.audit and safe.audit
        assert alternative.audit.transferred == alternative.audit.worst_loss == 1
        assert safe.audit.transferred == limit and safe.audit.worst_loss == limit
        assert report.recommended == "LOCAL"
        if limit:
            assert safe.audit.worst_drop > limit and safe.audit.breaches > 1
            assert any(m.first_breach for m in safe.audit.members if not m.direct_loss)
        else:
            assert baseline.timeline == safe.timeline
    trial = compare_joint(
        JointExperiment.model_validate(
            {"months": 12, "cash": 4, "income": 0, "routing": {"storage_cost": 5}}
        )
    ).trials[-1]
    end = trial.timeline[-1]
    assert end.routing and end.routing.debt == 5 * 12 * 12
    assert end.coordination and not end.coordination.bought


def test_cumulative_personal_guard_can_approve_a_genuine_improvement() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    for limit, expected in [(0, "LOCAL"), (5, "SAFE")]:
        report = compare_joint(
            JointExperiment.model_validate(
                {"seed": 42, "months": 60, "routing": {"loss_limit": limit}}
            )
        )
        final = report.trials[-1]
        assert report.recommended == expected
        assert final.produced > report.trials[1].produced
        assert final.audit and final.audit.worst_drop == 5 and not final.audit.worst_loss


def test_large_orders_and_many_edges_do_not_multiply_the_same_capacity() -> None:
    people = {f"s{i}": Position(70, capacity=1) for i in range(3)}
    jobs = [Job(f"p{i}", f"b{i}", 1) for i in range(7)]
    for j in jobs:
        people[j.producer] = Position(0)
        people[j.buyer] = Position(10)
    edges = [Link(f"s{i}", j.producer, False, True) for i in range(3) for j in jobs]
    result = optimize(TERMS, people, jobs, 7, edges, search=32)
    assert result.filled == 3 and result.optimal
    large = optimize(
        TERMS,
        {"s": Position(7_000_000, capacity=1_000_000), "p": Position(0), "b": Position(10_000_000)},
        [Job("p", "b", 1_000_000)],
        1_000_000,
        [Link("s", "p", False, True)],
        search=5,
    )
    assert large.filled == 1_000_000 and large.optimal


def test_small_allocations_match_independent_exhaustive_enumeration() -> None:
    from itertools import product

    # Enumerate all splits of two two-lot orders among all three routes,
    # including partial and empty assignments. Do not reuse solver constraints.
    splits = [(a, b, c) for a, b, c in product(range(3), repeat=3) if a + b + c <= 2]
    jobs = [Job("p", "buyer", 2), Job("q", "buyer", 2)]
    links = [Link("s", j.producer, True, True) for j in jobs]
    for h, f, u, cap in product((0, 1, 3), (1, 4, 6), (0, 2, 8, 11), (0, 2, 6)):
        result = optimize(
            Terms(10, 4, 2, h, f, u),
            {
                "s": Position(20, owned=3, release=2, capacity=2, limit=cap),
                "p": Position(9, limit=1),
                "q": Position(19, limit=cap),
                "buyer": Position(34),
            },
            jobs,
            1,
            links,
        )
        best = (0, 0, 0)
        for (a, b, c), (x, y, z) in product(splits, repeat=2):
            moved, own, spot = a + x, b + y, c + z
            n = moved + own + spot
            if n > 3 or moved + own > 2 or spot > 1 or own + spot > 2:
                continue
            if (own + spot) * (2 + f) + spot * 4 > 20 - 3 * h:
                continue
            if a * (2 + f + u) > 9 or x * (2 + f + u) > 19:
                continue
            if (moved + own and 4 + h - f < 0) or (spot and 4 - f < 0):
                continue
            donor = moved * max(0, 4 - u - h)
            loss = max(0, 2 + f + u - 10)
            if donor > cap or a * loss > 1 or x * loss > cap:
                continue
            best = max(best, (n, -donor - moved * loss, n * (4 - f) + (moved + own) * h))
        assert result.optimal
        changes = list(result.changes.values())
        assert (result.filled, -sum(m.loss for m in changes), sum(m.delta for m in changes)) == best


def test_severe_correlated_shortages_finish_on_both_control_paths() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    spec = JointExperiment.model_validate(
        {
            "seed": 38,
            "months": 60,
            "routing": {},
            "income": 9,
            "raw_cut_bps": 9500,
            "demand_cut_bps": 8000,
        }
    )
    assert all(t.audit and not t.audit.unfinished for t in compare_joint(spec).trials)
