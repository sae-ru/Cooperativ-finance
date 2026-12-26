"""Dynamic limits are signed, private, scoped and checked at the point of sale."""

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
from cooperative_clearing.modules.identity.domain.types import RoleCode, RoleGrant
from cooperative_clearing.modules.inventory.application.catalog import CatalogService
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.modules.operations.application.restore_consistency import (
    verify_restore_consistency,
)
from cooperative_clearing.modules.risk.application.trade import (
    Charge,
    check_trade,
    review_liquidity,
)
from cooperative_clearing.modules.risk.infrastructure.models import RiskPolicy
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.domain.errors import DomainError
from cooperative_clearing.shared.infrastructure.database import Database
from tests.integration.test_inventory_flow import create_actors, evidence
from tests.integration.test_risk_flow import grant_role


@pytest.mark.integration
async def test_plan_signatures_scopes_and_enforcement(tmp_path: Path) -> None:
    settings = Settings(service_name="liquidity-check", blob_root=tmp_path)
    db = Database.from_settings(settings)
    await initialize_node(settings)
    coop, people, members = await create_actors(db)
    try:
        await grant_role(db, people, "admin", RoleCode.COOPERATIVE_ADMIN, coop)
        proof = await evidence(db, settings, people["admin"], coop, b"budget proof", "budget.txt")
        check = await evidence(db, settings, people["risk"], coop, b"reviewed", "review.txt")
        async with db.session() as session:
            await CatalogService(settings).create_unit(
                session,
                principal=people["admin"],
                cooperative_id=coop,
                code="CASH",
                name="Budget",
                symbol="C",
                dimension="VALUATION",
                decimal_scale=2,
                idempotency_key=str(uuid4()),
                request_id=None,
            )
            await session.commit()
        buyer = members["owner"]
        limits = {
            "debt": "100",
            "receivables": "100",
            "related_debt": "120",
            "related_receivables": "120",
        }
        controls = {
            "horizon_days": 14,
            "weight_bps": 2500,
            "valid_until": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
            "budgets": {str(buyer): "60.25"},
        }
        body = {
            "cooperative_id": str(coop),
            "denomination": "CASH",
            "trade_limits": limits,
            "liquidity": controls,
            "max_member_exposure": "100",
            "max_related_exposure": "200",
            "max_guarantee_chain_depth": 1,
            "protected_amount_rule": "No use",
            "related_party_rule": "Aggregate",
            "approval_reference": "CASH-1",
            "evidence_ids": [str(proof)],
        }
        app = create_app(settings)
        path = "/api/v1/risk/policies"
        user = people["admin"]
        app.dependency_overrides[get_principal] = lambda: user

        def key() -> dict[str, str]:
            return {"Idempotency-Key": str(uuid4())}

        with TestClient(app) as client:
            static = client.post(
                path, headers=key(), json={k: v for k, v in body.items() if k != "liquidity"}
            )
            assert static.status_code == 201
            static_url = f"{path}/{static.json()['data']['object_id']}/liquidity"
            trial = client.get(
                static_url, params={"horizon_days": 14, "weight_bps": 100, "common_budget": "50.25"}
            )
            assert trial.status_code == 200, trial.text
            assert trial.json()["data"]["valid_until"] is None
            assert all(
                Decimal(row["ceiling"]) == Decimal("50.25")
                for row in trial.json()["data"]["members"]
            )
            for invalid in (
                {"weight_bps": 10001},
                {"budgets": {str(uuid4()): "10"}},
                {"budgets": {str(buyer): "60.251"}},
                {"budgets": {str(buyer): "101"}},
                {"valid_until": "2020-01-01T00:00:00Z"},
            ):
                result = client.post(
                    path, headers=key(), json={**body, "liquidity": {**controls, **invalid}}
                )
                assert result.status_code in (409, 422)
            headers = key()
            proposed = client.post(path, json=body, headers=headers)
            assert proposed.status_code == 201, proposed.text
            pid = proposed.json()["data"]["object_id"]
            assert client.post(path, json=body, headers=headers).json()["data"]["replayed"]
            url = f"{path}/{pid}/liquidity"
            detail = client.get(url)
            assert detail.status_code == 200 and "no-store" in detail.headers["cache-control"]
            assert any(
                m["member_id"] == str(buyer) and Decimal(m["budget"]) == Decimal("60.25")
                for m in detail.json()["data"]["members"]
            )
            assert client.get(url + "?horizon_days=10&weight_bps=50").status_code == 409
            user = people["controller"]
            assert client.get(url).status_code == 403
            public = next(x for x in client.get(path).json()["data"] if x["id"] == pid)
            assert "liquidity_plan" not in public and "budgets" not in str(public["terms_payload"])
            user = replace(
                people["risk"], roles=(RoleGrant(uuid4(), RoleCode.RISK_ADMIN, uuid4()),)
            )
            assert client.get(url).status_code == 404
            user = people["risk"]
            approval = {
                "expected_version": 1,
                "terms_hash": public["terms_hash"],
                "evidence_ids": [str(check)],
            }
            approved = client.post(f"{path}/{pid}/approval", headers=key(), json=approval)
            assert approved.status_code == 201, approved.text
        async with db.session() as session:
            policy = await session.get(RiskPolicy, UUID(pid))
            assert policy is not None
            restored = await verify_restore_consistency(settings)
            assert not any(f.component == "liquidity" for f in restored.failures)
            event = await session.scalar(
                select(SignedEvent).where(SignedEvent.event_id == policy.proposed_event_id)
            )
            assert event is not None and "budgets" not in str(event.payload)
            assert event.payload["liquidity"] == policy.terms_payload["liquidity"]
            charge = Charge(buyer, members["admin"], Decimal("60.25"))
            assert "liquidity" in await check_trade(session, coop, "CASH", [charge])
            with patch(
                "cooperative_clearing.modules.risk.application.liquidity.datetime", wraps=datetime
            ) as clock:
                clock.now.return_value = datetime.now(UTC) + timedelta(days=4)
                with pytest.raises(DomainError, match="RISK_TRADE_LIQUIDITY_EXCEEDED"):
                    await check_trade(session, coop, "CASH", [charge])
            with pytest.raises(DomainError, match="RISK_TRADE_LIQUIDITY_EXCEEDED"):
                await check_trade(
                    session, coop, "CASH", [charge, replace(charge, amount=Decimal("0.01"))]
                )
            policy.liquidity_plan = {"budgets": {str(buyer): "100"}}
            with pytest.raises(DomainError, match="RISK_LIQUIDITY_INCONSISTENT"):
                await review_liquidity(session, policy)
            await session.rollback()
    finally:
        await db.dispose()
