from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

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
from cooperative_clearing.modules.identity.domain.types import RoleCode
from cooperative_clearing.modules.inventory.application.catalog import CatalogService
from cooperative_clearing.modules.journal.application.service import verify_journal
from cooperative_clearing.modules.node.infrastructure.models import NodeProfile
from cooperative_clearing.modules.risk.application.liquidity import LiquidityDraft
from cooperative_clearing.modules.risk.application.service import RiskService
from cooperative_clearing.modules.risk.application.trade import Charge, check_trade
from cooperative_clearing.modules.risk.infrastructure.models import RiskPolicy
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.domain.errors import DomainError
from cooperative_clearing.shared.infrastructure.database import Database
from tests.integration.test_inventory_flow import create_actors, evidence
from tests.integration.test_risk_flow import grant_role


@asynccontextmanager
async def debt_context(tmp_path: Path, bps: int = 0):
    settings = Settings(service_name="workout-flow", blob_root=tmp_path)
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
                liquidity=LiquidityDraft(
                    14,
                    2500,
                    start + timedelta(days=60),
                    {members[k]: Decimal(100) for k in ("custodian_a", "custodian_b")},
                    workout_bps=bps,
                ),
                max_guarantee_chain_depth=1,
                protected_amount_rule="Do not debit",
                related_party_rule="Aggregate",
                approval_reference="TRADE-BOARD",
                evidence_ids=[proof],
                idempotency_key=str(uuid4()),
                request_id=None,
            )
            policy = await session.get(RiskPolicy, proposed.object_id)
            assert policy and policy.terms_payload["trade_limits"]
            terms_plan = policy.terms_payload["liquidity"]
            assert isinstance(terms_plan, dict) and ("workout_bps" in terms_plan) == bool(bps)
            policy_hash = policy.terms_hash
            await risk.approve_policy(
                session,
                principal=people["risk"],
                policy_id=proposed.object_id,
                expected_version=1,
                terms_hash=policy_hash,
                evidence_ids=[approval],
                idempotency_key=str(uuid4()),
                request_id=None,
            )
            await session.commit()
        buyer, supplier, amount = "custodian_a", "custodian_b", "24"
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
                        due_at=start + timedelta(days=1),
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
            await exchange.confirm_deal(
                session,
                principal=people[supplier],
                deal_id=deal.id,
                terms_hash=deal.terms_hash,
                terms_version=1,
                expected_version=2,
                idempotency_key=str(uuid4()),
                request_id=None,
            )
            await session.commit()
            row = await session.scalar(select(Obligation).where(Obligation.deal_id == deal.id))
            assert row
            oid, version, original_date = row.id, row.version, row.due_at

        yield (
            settings,
            db,
            coop,
            people,
            members,
            start,
            policy.id,
            oid,
            version,
            original_date,
            proof,
        )
    finally:
        await db.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("bps", [0, 3000])
async def test_workout_bilateral_consent_and_live_credit(tmp_path: Path, bps: int) -> None:
    async with debt_context(tmp_path, bps) as context:
        settings, db, coop, people, members, start, _, oid, version, original_date, proof = context
        buyer, supplier = "custodian_a", "custodian_b"
        app = create_app(settings)
        user = people[buyer]
        app.dependency_overrides[get_principal] = lambda: user
        root = f"/api/v1/exchange/obligations/{oid}"
        path = root + "/workout"

        def key():
            return {"Idempotency-Key": str(uuid4())}

        terms = {"periods": 3, "interval_days": 7, "expected_version": version}

        async def check(amount: str, allowed: bool):
            async with db.session() as session:
                charge = Charge(members[buyer], members[supplier], Decimal(amount))
                if allowed:
                    assert "liquidity" in await check_trade(session, coop, "TEST_CREDIT", [charge])
                else:
                    with pytest.raises(DomainError, match="RISK_TRADE_LIQUIDITY_EXCEEDED"):
                        await check_trade(session, coop, "TEST_CREDIT", [charge])

        with (
            TestClient(app) as client,
            patch(
                "cooperative_clearing.modules.exchange.application.workout.datetime", wraps=datetime
            ) as clock,
            patch(
                "cooperative_clearing.modules.risk.application.liquidity.datetime", wraps=datetime
            ) as risk_clock,
        ):
            clock.now.return_value = risk_clock.now.return_value = start
            assert client.post(path, headers=key(), json=terms).status_code == 409
            clock.now.return_value = risk_clock.now.return_value = start + timedelta(days=2)
            await check("1", False)
            user = people["risk"]
            assert client.get(path).status_code == 404
            assert client.post(path, headers=key(), json=terms).status_code == 404
            user = people[buyer]
            proposal = client.post(path, headers=key(), json=terms)
            assert proposal.status_code == 201, proposal.text
            view = client.get(path)
            assert "no-store" in view.headers["cache-control"]
            pending = view.json()["data"]
            assert pending["status"] == "PROPOSED" and not pending["can_decide"]
            decision = {"proposal_hash": pending["proposal_hash"], "approve": True}
            assert client.post(path, headers=key(), json=decision).status_code == 403
            user = people[supplier]
            assert (
                client.post(
                    path, headers=key(), json={**decision, "proposal_hash": "sha256:" + "0" * 64}
                ).status_code
                == 409
            )
            assert (
                client.post(path, headers=key(), json={**decision, "approve": False}).status_code
                == 201
            )
            user = people[buyer]
            assert client.post(path, headers=key(), json=terms).status_code == 201
            user = people[supplier]
            assert client.post(path, headers=key(), json=decision).status_code == 409
            decision["proposal_hash"] = client.get(path).json()["data"]["proposal_hash"]
            clock.now.return_value = start + timedelta(days=9)
            assert client.get(path).json()["data"]["status"] == "STALE"
            assert client.post(path, headers=key(), json=decision).status_code == 409
            clock.now.return_value = start + timedelta(days=2)
            headers = key()
            accepted = client.post(path, headers=headers, json=decision)
            assert accepted.status_code == 201, accepted.text
            assert client.post(path, headers=headers, json=decision).json()["data"]["replayed"]
            assert client.get(path).json()["data"]["status"] == "WAITING"
            await check("1", False)
            user = people[buyer]
            assert client.post(path, headers=key(), json=terms).status_code == 409

            async def record_installment() -> None:
                nonlocal user
                user = people[buyer]
                current = client.get(path).json()["data"]["version"]
                submitted = client.post(
                    root + "/fulfillments",
                    headers=key(),
                    json={
                        "quantity": "8",
                        "quality_claim": "Payment",
                        "location_text": "Office",
                        "performed_at": datetime.now(UTC).isoformat(),
                        "expected_version": current,
                    },
                )
                assert submitted.status_code == 201, submitted.text
                assert client.get(path).json()["data"]["status"] == "SUSPENDED"
                await check("1", False)
                user = people[supplier]
                fid = submitted.json()["data"]["object_id"]
                receipt = client.post(
                    f"/api/v1/exchange/fulfillments/{fid}/acceptance",
                    headers=key(),
                    json={
                        "accepted_quantity": "8",
                        "quality_status": "OK",
                        "notes": "Payment accepted",
                        "evidence_ids": [str(proof)],
                        "expected_fulfillment_version": 1,
                        "expected_obligation_version": current + 1,
                    },
                )
                assert receipt.status_code == 201, receipt.text

            await record_installment()
            progress = client.get(path).json()["data"]
            assert progress["status"] == "ON_TRACK" and Decimal(progress["remaining"]) == 16
            await check("14", bool(bps))
            await check("14.01", False)
            clock.now.return_value = risk_clock.now.return_value = start + timedelta(days=17)
            missed = client.get(path).json()["data"]
            assert missed["status"] == "MISSED" and Decimal(missed["progress"]["due_now"]) == 8
            await check("0.01", False)
            # Catching up restores only the conditional cap. Full payment retires it.
            await record_installment()
            assert client.get(path).json()["data"]["status"] == "ON_TRACK"
            await check("22", bool(bps))
            await check("22.01", False)
            await record_installment()
            closed = client.get(path).json()["data"]
            assert closed["status"] == "COMPLETED" and not closed["progress"]["future"]
            await check("90", True)
        async with db.session() as session:
            node = await session.scalar(
                select(NodeProfile).where(NodeProfile.node_code == settings.node_code)
            )
            assert node and (await verify_journal(session, node.id)).ok
            row = await session.get(Obligation, oid)
            assert row and row.due_at == original_date and row.quantity_total == 24
            assert row.quantity_fulfilled == 24 and row.quantity_cleared == 0
