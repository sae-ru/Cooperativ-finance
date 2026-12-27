import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from cooperative_clearing.api.dependencies import get_principal
from cooperative_clearing.cli import initialize_node
from cooperative_clearing.main import create_app
from cooperative_clearing.modules.exchange.application.service import (
    ExchangeService,
    ObligationDraft,
)
from cooperative_clearing.modules.exchange.infrastructure.models import Deal, Obligation
from cooperative_clearing.modules.identity.domain.types import RoleCode, RoleGrant
from cooperative_clearing.modules.inventory.application.catalog import CatalogService
from cooperative_clearing.modules.journal.application.service import verify_journal
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.modules.node.infrastructure.models import NodeProfile
from cooperative_clearing.modules.risk.application.reserve import ReserveDecision, reserve_command
from cooperative_clearing.modules.risk.application.service import RiskService
from cooperative_clearing.modules.risk.infrastructure.models import RiskPolicy
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.domain.errors import DomainError
from cooperative_clearing.shared.infrastructure.database import Database
from tests.integration.test_inventory_flow import create_actors, evidence
from tests.integration.test_risk_flow import grant_role


@pytest.mark.integration
@pytest.mark.parametrize("adaptive", [False, True])
async def test_shared_pool_workflow(tmp_path: Path, adaptive: bool) -> None:
    settings = Settings(service_name="reserve-workflow", blob_root=tmp_path)
    await initialize_node(settings)
    db = Database.from_settings(settings)
    coop, people, members = await create_actors(db)
    risk = RiskService(settings)
    exchange = ExchangeService(settings)
    start = datetime.now(UTC)
    try:
        await grant_role(db, people, "admin", RoleCode.COOPERATIVE_ADMIN, coop)
        proof = await evidence(
            db, settings, people["admin"], coop, b"explicit gross trade limits", "limits.txt"
        )
        approval = await evidence(
            db, settings, people["risk"], coop, b"independent review", "approval.txt"
        )
        async with db.session() as session:
            unit = await CatalogService(settings).create_unit(
                session,
                principal=people["admin"],
                cooperative_id=coop,
                code="TEST_CREDIT",
                name="Contract limit",
                symbol="TC",
                dimension="VALUATION",
                decimal_scale=2,
                idempotency_key=str(uuid4()),
                request_id=None,
            )
            await session.commit()

        async def activate_policy():
            async with db.session() as session:
                proposed = await risk.propose_policy(
                    session,
                    principal=people["admin"],
                    cooperative_id=coop,
                    denomination="TEST_CREDIT",
                    max_member_exposure=Decimal(1),
                    max_related_exposure=Decimal(2),
                    trade_limits={
                        "debt": Decimal(100),
                        "receivables": Decimal(95),
                        "related_debt": Decimal(110),
                        "related_receivables": Decimal(110),
                    },
                    max_guarantee_chain_depth=1,
                    protected_amount_rule="Do not debit",
                    related_party_rule="Aggregate",
                    approval_reference="TRADE-BOARD",
                    evidence_ids=[policy_proof],
                    idempotency_key=str(uuid4()),
                    request_id=None,
                )
                policy = await session.get(RiskPolicy, proposed.object_id)
                assert policy and policy.terms_payload["trade_limits"]
                policy_hash = policy.terms_hash
                await risk.approve_policy(
                    session,
                    principal=people["risk"],
                    policy_id=proposed.object_id,
                    expected_version=1,
                    terms_hash=policy_hash,
                    evidence_ids=[policy_check],
                    idempotency_key=str(uuid4()),
                    request_id=None,
                )
                await session.commit()
                return proposed

        policy_proof, policy_check = proof, approval
        proposed = await activate_policy()

        async def prepare(buyer: str, supplier: str, amount: str) -> tuple[UUID, str, str]:
            async with db.session() as session:
                result = await exchange.propose_deal(
                    session,
                    principal=people["admin"],
                    cooperative_id=coop,
                    title="Test credit line",
                    obligations=[
                        ObligationDraft(
                            debtor_member_id=members[buyer],
                            creditor_member_id=members[supplier],
                            subject_type="OTHER",
                            subject_id=None,
                            description="Test trade",
                            quality_criteria="Exact",
                            fulfillment_place="Local ledger",
                            due_at=start + timedelta(days=4 if buyer == "custodian_a" else 1),
                            unit_id=unit.object_id,
                            quantity=Decimal(amount),
                            partial_allowed=True,
                            evidence_required=False,
                            confirmation_method="Both parties",
                            substitute_policy="No substitution",
                            valuation_source="Test decision",
                            clearing_allowed=True,
                        )
                    ],
                    idempotency_key=str(uuid4()),
                    request_id=None,
                )
                deal = await session.get(Deal, result.object_id)
                assert deal
                await exchange.confirm_deal(
                    session,
                    principal=people[buyer],
                    deal_id=deal.id,
                    terms_hash=deal.terms_hash,
                    terms_version=1,
                    expected_version=1,
                    idempotency_key=str(uuid4()),
                    request_id=None,
                )
                await session.commit()
                return deal.id, deal.terms_hash, supplier

        async def confirm(item: tuple[UUID, str, str]) -> str:
            async with db.session() as session:
                try:
                    await exchange.confirm_deal(
                        session,
                        principal=people[item[2]],
                        deal_id=item[0],
                        terms_hash=item[1],
                        terms_version=1,
                        expected_version=2,
                        idempotency_key=str(uuid4()),
                        request_id=None,
                    )
                    await session.commit()
                    return "OK"
                except DomainError as exc:
                    await session.rollback()
                    return exc.code

        async with db.session() as session:
            link = await risk.propose_related_link(
                session,
                principal=people["risk"],
                cooperative_id=coop,
                member_a_id=members["controller"],
                member_b_id=members["custodian_b"],
                relation_type="RELATED",
                source_statement="Shared control",
                evidence_ids=[proof],
                idempotency_key=str(uuid4()),
                request_id=None,
            )
            await risk.decide_related_link(
                session,
                principal=people["auditor"],
                link_id=link.object_id,
                approve=True,
                decision_notes="Reviewed shared control",
                evidence_ids=[approval],
                expected_version=1,
                idempotency_key=str(uuid4()),
                request_id=None,
            )
            await session.commit()
        for payer in ("controller", "custodian_b"):
            assert await confirm(await prepare(payer, "custodian_a", "30")) == "OK"
        assert await confirm(await prepare("custodian_a", "admin", "60")) == "OK"
        await grant_role(db, people, "admin", RoleCode.RISK_ADMIN, coop)

        async def receipt(text: str) -> str:
            return str(
                await evidence(
                    db,
                    settings,
                    people["admin"],
                    coop,
                    text.encode(),
                    "proof.txt",
                    kind="RISK_RESERVE",
                )
            )

        proof = UUID(await receipt("reserve rules"))
        approval = await evidence(
            db, settings, people["risk"], coop, b"reserve audit", "check.txt", kind="RISK_RESERVE"
        )
        first, second, payout = [await receipt(n) for n in ("deposit 1", "deposit 2", "paid")]
        path = f"/api/v1/risk/policies/{proposed.object_id}/reserve"
        app = create_app(settings)
        user = people["admin"]
        app.dependency_overrides[get_principal] = lambda: user
        recipient = str(members["custodian_a"])
        with TestClient(app) as client:

            def get(params=None):
                result = client.get(path, params=params)
                assert result.status_code == 200, result.text
                assert "no-store" in result.headers["cache-control"]
                return result.json()["data"]

            def submit(data, status=201):
                nonlocal user
                user = people["admin"]
                headers = {"Idempotency-Key": str(uuid4())}
                body = {"evidence_id": str(proof), **data}
                response = client.post(path + "/proposals", json=body, headers=headers)
                assert response.status_code == status, response.text
                if status == 201:
                    retry = client.post(path + "/proposals", json=body, headers=headers)
                    assert retry.json()["data"]["replayed"] is True
                    return next(
                        e
                        for e in get()["entries"]
                        if e["id"] == response.json()["data"]["object_id"]
                    )

            def decide(entry, approve=True, status=201, actor="risk", **overrides):
                nonlocal user
                user = people[actor]
                headers = {"Idempotency-Key": str(uuid4())}
                body = {
                    "proposal_hash": entry["proposal_hash"],
                    "evidence_id": str(approval),
                    "approve": approve,
                    **overrides,
                }
                url = path + "/" + entry["id"] + "/decision"
                result = client.post(url, json=body, headers=headers)
                assert result.status_code == status, result.text
                if status == 201:
                    assert client.post(url, json=body, headers=headers).json()["data"]["replayed"]

            assert not get()["rules"]
            user = people["controller"]
            assert client.get(path).status_code == 403
            assert client.get(f"/api/v1/evidence/{first}/content").status_code == 403
            user = replace(
                people["risk"], roles=(RoleGrant(uuid4(), RoleCode.RISK_ADMIN, uuid4()),)
            )
            assert client.get(path).status_code == 404
            user = people["auditor"]
            assert not get()["entries"]
            assert client.get(f"/api/v1/evidence/{first}/content").content == b"deposit 1"
            assert (
                client.post(
                    path + "/proposals",
                    json={"operation": "RULES", "evidence_id": str(proof)},
                    headers={"Idempotency-Key": str(uuid4())},
                ).status_code
                == 403
            )
            fund = {
                "operation": "FUND",
                "amount": "50",
                "reference": "Bank   ticket 1",
                "evidence_id": first,
                "member_id": str(members["owner"]),
            }
            submit(fund, 409)
            rules = {
                "target": "70",
                "protected_floor": "10",
                "member_cap": "60",
                "group_cap": "65",
                "horizon_days": 14,
            }
            submit({"operation": "RULES", "rules": {**rules, "target": "0"}}, 422)
            pending = submit({"operation": "RULES", "rules": rules})
            decide(pending, status=403, actor="admin", evidence_id=second)
            decide(pending, status=403, evidence_id=str(proof))
            decide(pending, status=409, proposal_hash="sha256:" + "0" * 64)
            decide(pending)
            assert sum(map(Decimal, get()["suggested"].values())) == 70
            submit({**fund, "amount": "2.001"}, 422)
            submit({**fund, "member_id": str(members["admin"])}, 403)
            pending = submit(fund)
            assert Decimal(get()["balance"]) == 0
            submit({**fund, "reference": "Other"}, 409)
            decide(pending)
            submit(
                {**fund, "reference": " BANK ticket 1 ", "evidence_id": second, "amount": "1"}, 409
            )
            submit({**fund, "reference": "Other", "amount": "1"}, 409)
            assert "Bank   ticket" not in str(get())
            assert Decimal(get()["available"]) == 40
            submit({**fund, "reference": "Deposit 2", "amount": "21", "evidence_id": second}, 409)
            stop_ids = sorted(str(members[m]) for m in ("custodian_b", "controller"))
            report = get({"stop": stop_ids[0]})
            assert report["trial"]["stopped"] == stop_ids
            assert Decimal(report["trial"]["direct"]) == 60
            assert Decimal(report["trial"]["secondary_after"]) == 20
            assert not report["snapshot_hash"]
            assert not get()["snapshot_hash"]
            assert client.get(path, params={"stop": str(uuid4())}).status_code == 422
            assert Decimal(get()["outlook"]["amount"]) == 60
            assert client.get(path, params={"waves": 2}).status_code == 422
            assert client.get(path, params={"stop": stop_ids[0], "refill": "1"}).status_code == 422
            repeated = {
                "waves": 5,
                "freeze": 2,
                "relapse": 4,
                "refill": "5.01",
                "stop": stop_ids[0],
            }
            live = get()
            assert Decimal(live["arrears"]["total"]) == 0
            path_report = get(repeated)
            assert not path_report["snapshot_hash"] and not path_report["sequence"]
            scenario = path_report["distress"]
            assert scenario["relapse_during_recovery"] and len(scenario["periods"]) == 5
            assert Decimal(scenario["periods"][0]["paid"]) == 40
            assert Decimal(scenario["periods"][1]["opening_arrears"]) == 80
            assert scenario["periods"][1]["persistent_debtors"] == 3
            trial = get(
                {**repeated, "credit_bps": 5000, "workout_periods": 3, "counter_demand": True}
            )
            assert not trial["snapshot_hash"] and trial["distress"]["control"]
            steps = trial["distress"]["periods"]
            assert steps[0] == scenario["periods"][0]
            assert (
                Decimal(steps[1]["workout"]["scheduled"])
                + Decimal(steps[1]["workout"]["postponed"])
                == 80
            )
            for invalid in (
                {"workout_periods": 1},
                {"credit_bps": 5000, "pause_credit": True},
                {"credit_bps": 10001},
            ):
                assert client.get(path, params={**repeated, **invalid}).status_code == 422
            paused = get({**repeated, "pause_credit": True})["distress"]["periods"]
            cashless = get({**repeated, "cashless": True})["distress"]["periods"]
            assert Decimal(cashless[0]["opening_cash"]) == 0
            assert Decimal(cashless[2]["old_paid"]) < Decimal(scenario["periods"][2]["old_paid"])
            assert Decimal(paused[0]["deferred"]) == 0
            assert Decimal(paused[1]["deferred"]) == 120
            assert client.get(path, params={"pause_credit": True}).status_code == 422
            assert get()["balance"] == live["balance"] and get()["entries"] == live["entries"]
            for bad in ({"relapse": 3}, {"freeze": 0}, {"waves": 1}, {"relapse": 6}, {"freeze": 6}):
                assert client.get(path, params={**repeated, **bad}).status_code == 422
            with patch("cooperative_clearing.modules.risk.application.reserve.datetime") as now:
                now.now.return_value = start + timedelta(days=16)
                debt = get()["arrears"]
                assert Decimal(debt["total"]) == 120 and Decimal(debt["over_horizon"]) == 60
                assert debt["members"][0]["oldest_days"] == 15
                aged = get(repeated)["distress"]["periods"]
                assert Decimal(aged[0]["opening_arrears"]) == 120
                assert all(Decimal(step["new_due"]) == 0 for step in aged)
            if adaptive:
                plan = {
                    "future_waves": 2,
                    "target_ceiling": "210",
                    "member_ceiling": "95",
                    "group_ceiling": "120",
                }
                adaptive_rules = {**rules, "member_cap": "20", "group_cap": "40", "adaptive": plan}
                for invalid in (
                    {"future_waves": True},
                    {"group_ceiling": "40"},
                    {"target_ceiling": "70.001"},
                ):
                    submit(
                        {
                            "operation": "RULES",
                            "rules": {**adaptive_rules, "adaptive": {**plan, **invalid}},
                        },
                        422,
                    )
                draft = submit({"operation": "RULES", "rules": adaptive_rules})
                assert not get()["adjustment"]
                decide(draft)
                live = get()
                assert Decimal(live["adjustment"]["effective_target"]) == 130
                assert sum(map(Decimal, live["suggested"].values())) == 80
                topup = {
                    **fund,
                    "evidence_id": second,
                    "reference": "Second receipt",
                    "amount": "80",
                }
                submit({**topup, "amount": "81"}, 409)
                pending = submit(topup)
                assert Decimal(pending["terms"]["funding_target"]) == 130
                with patch("cooperative_clearing.modules.risk.application.reserve.datetime") as now:
                    now.now.return_value = start + timedelta(days=2)
                    decide(pending, status=409)
                decide(pending)
                params = {"waves": 3, "stop": stop_ids[0]}
                scenario = get(params)
                assert not scenario["snapshot_hash"]
                assert Decimal(scenario["adjustment"]["effective_target"]) == 130
                assert scenario["sequence"]["periods_to_restore"] is None
                waves = scenario["sequence"]["waves"]
                assert len(waves) == 3 and Decimal(waves[0]["paid"]) == 60
                assert (
                    Decimal(waves[0]["extra"]) == 40 and waves[1]["opening"] == waves[0]["closing"]
                )
                assert sum(Decimal(w["paid"]) for w in waves) <= 95
                assert client.get(path, params={**params, "refill": "0.001"}).status_code == 422
                assert get({**params, "refill": "10"})["sequence"]["periods_to_restore"] is not None
                assert Decimal(get()["balance"]) == 130 and not get()["holds"]
                with patch("cooperative_clearing.modules.risk.application.reserve.datetime") as now:
                    now.now.return_value = start + timedelta(days=2)
                    actual = get()
                    assert Decimal(actual["adjustment"]["effective_target"]) == 190
                    offer = submit(
                        {"operation": "ALLOCATE", "snapshot_hash": actual["snapshot_hash"]}
                    )
                    assert Decimal(offer["terms"]["adjustment"]["extra_allocation"]) == 40
                    decide(offer)
                    reserved = get()
                    assert Decimal(reserved["held"]) == 60 and Decimal(reserved["available"]) == 60
                    assert Decimal(reserved["adjustment"]["effective_target"]) == 190
                    assert Decimal(reserved["trial"]["allocated"]) == 0
                    waves = get(params)["sequence"]["waves"]
                    assert [Decimal(w["settled_holds"]) for w in waves] == [60, 0, 0]
                    carried = get(repeated)["distress"]["periods"]
                    assert [Decimal(w["settled_holds"]) for w in carried] == [60, 0, 0, 0, 0]
                    assert Decimal(carried[0]["paid"]) == 0 and Decimal(get()["held"]) == 60
                    assert Decimal(get()["held"]) == 60
                return
            with patch("cooperative_clearing.modules.risk.application.reserve.datetime") as clock:
                clock.now.return_value = start + timedelta(days=2)

                def allocate():
                    return submit(
                        {"operation": "ALLOCATE", "snapshot_hash": get()["snapshot_hash"]}
                    )

                stale = allocate()
                decide(
                    submit(
                        {**fund, "reference": "Deposit 2", "amount": "20", "evidence_id": second}
                    )
                )
                decide(stale, status=409)
                decide(stale, False)
                assert Decimal(get()["trial"]["allocated"]) == 60
                options = [allocate(), allocate()]

                async def approve_one(entry):
                    async with db.session() as session:
                        try:
                            await reserve_command(
                                session,
                                settings,
                                people["risk"],
                                proposed.object_id,
                                ReserveDecision(
                                    evidence_id=approval,
                                    proposal_hash=entry["proposal_hash"],
                                    approve=True,
                                ),
                                UUID(entry["id"]),
                                str(uuid4()),
                                None,
                            )
                            await session.commit()
                            return "OK"
                        except DomainError as exc:
                            await session.rollback()
                            return exc.code

                results = await asyncio.gather(*(approve_one(e) for e in options))
                assert sorted(results) == ["OK", "RISK_RESERVE_STALE"]
                decide(options[results.index("RISK_RESERVE_STALE")], False)
                statement = get()
                assert Decimal(statement["held"]) == 60 and Decimal(statement["available"]) == 0
                assert not statement["snapshot_hash"]
                assert Decimal(statement["trial"]["secondary_paid"]) == 60
                assert Decimal(statement["trial"]["secondary_before"]) == 0
                hold = statement["holds"][0]
                assert hold["member_id"] == recipient
                close = {"member_id": recipient, "allocation_id": hold["allocation_id"]}
                release = submit({"operation": "RELEASE", **close})
                submit(
                    {"operation": "PAY", **close, "reference": "paid 1", "evidence_id": payout}, 409
                )
                decide(release)
                assert Decimal(get()["available"]) == 60
                allocation = allocate()
                decide(allocation)
                close["allocation_id"] = allocation["id"]
                movement = submit(
                    {"operation": "PAY", **close, "reference": "paid 1", "evidence_id": payout}
                )
                assert Decimal(get()["paid"]) == 0
                # A replacement freezes new spending. Prior holds still need reconciliation.
                replacement = await activate_policy()
                assert client.get(path).status_code == 409
                path = f"/api/v1/risk/policies/{replacement.object_id}/reserve"
                frozen = get()
                assert frozen["rules"] is None and Decimal(frozen["held"]) == 60
                assert Decimal(frozen["available"]) == 0 and not frozen["snapshot_hash"]
                decide(movement)
                decide(submit({"operation": "RULES", "rules": rules}))
                submit({"operation": "RELEASE", **close}, 409)
                statement = get()
                assert Decimal(statement["paid"]) == 60 and Decimal(statement["held"]) == 0
                assert Decimal(statement["balance"]) == 10 and Decimal(statement["missing"]) == 60
                assert Decimal(statement["trial"]["need"]) == 0
                assert Decimal(statement["trial"]["secondary_paid"]) == 0
                assert Decimal(statement["trial"]["direct"]) == 60
        async with db.session() as session:
            node = await session.scalar(
                select(NodeProfile).where(NodeProfile.node_code == settings.node_code)
            )
            assert node and (await verify_journal(session, node.id)).ok
            events = await session.scalars(
                select(SignedEvent).where(
                    SignedEvent.aggregate_type == "liquidity_reserve",
                    SignedEvent.actor_organization_id == coop,
                )
            )
            assert all("_command_assurance" in event.payload for event in events)
            obligations = await session.scalars(
                select(Obligation).where(Obligation.cooperative_id == coop)
            )
            assert all(o.quantity_fulfilled == o.quantity_cleared == 0 for o in obligations)
    finally:
        await db.dispose()
