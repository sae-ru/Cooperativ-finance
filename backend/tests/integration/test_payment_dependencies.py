"""Read-only API and scope checks against an actual PostgreSQL snapshot."""

from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from cooperative_clearing.api.dependencies import get_principal
from cooperative_clearing.cli import initialize_node, seed_demo
from cooperative_clearing.main import create_app
from cooperative_clearing.modules.clearing.application.demo import _principal
from cooperative_clearing.modules.clearing.infrastructure.models import ClearingPolicy
from cooperative_clearing.modules.identity.application.bootstrap import stable_id
from cooperative_clearing.modules.identity.domain.types import RoleCode, RoleGrant
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.infrastructure.database import Database


@pytest.mark.integration
async def test_private_payment_review_and_catalog_do_not_post() -> None:
    settings = Settings(service_name="payment-review")
    await initialize_node(settings)
    await seed_demo(settings)
    database = Database.from_settings(settings)
    coop = stable_id("cooperative", settings.node_code)
    controller = _principal(
        "security",
        stable_id("member", "demo-member-elena"),
        coop,
        (("demo-role", "security:CLEARING_CONTROLLER", RoleCode.CLEARING_CONTROLLER),),
    )
    buyer = replace(
        controller,
        user_id=stable_id("demo-user", "farmer"),
        member_id=stable_id("member", "demo-member-ivan"),
        login="farmer",
        roles=(
            RoleGrant(
                stable_id("demo-role", "farmer:EXCHANGE_PARTICIPANT"),
                RoleCode.EXCHANGE_PARTICIPANT,
                coop,
            ),
        ),
    )
    count = select(func.count()).select_from(SignedEvent)
    try:
        async with database.read_snapshot() as session:
            assert await session.scalar(text("SHOW transaction_read_only")) == "on"
            assert await session.scalar(text("SHOW transaction_isolation")) == "repeatable read"
            policy = (
                await session.execute(
                    select(ClearingPolicy)
                    .join(UnitOfMeasure, ClearingPolicy.valuation_unit_id == UnitOfMeasure.id)
                    .where(
                        ClearingPolicy.cooperative_id == coop,
                        ClearingPolicy.status == "ACTIVE",
                        UnitOfMeasure.code == "DEMO_SHARE",
                    )
                )
            ).scalar_one()
            before = await session.scalar(count)
        app = create_app(settings)
        path = f"/api/v1/clearing/policies/{policy.id}/payment-dependencies"
        body = {"horizon_days": 14, "buffer": "0"}
        current = controller
        app.dependency_overrides[get_principal] = lambda: current
        with TestClient(app) as client:
            response = client.post(path, json=body)
            assert response.status_code == 200, response.text
            data = response.json()["data"]
            assert data["unit"] == "DEMO_SHARE" and data["cooperative_id"] == str(coop)
            assert isinstance(data["report"]["due"], str)
            for invalid in (
                {"horizon_days": 91},
                {"buffer": "0.001"},
                {"buffer": "-1"},
                {"stop_member": str(uuid4())},
                {"member_id": str(uuid4())},
            ):
                assert client.post(path, json={**body, **invalid}).status_code == 422
            current = replace(controller, roles=(RoleGrant(uuid4(), RoleCode.RISK_ADMIN, uuid4()),))
            assert client.post(path, json=body).status_code == 404
            current = buyer
            assert client.post(path, json=body).status_code == 403
            review = "/api/v1/federation/catalog/reciprocity"
            payload = dict(
                mode="DIRECT",
                product_code="SERVICE.NO.MATCH",
                quantity="1",
                unit_code="HOUR",
                valuation_unit="COOP",
                destination_region="EAST",
            )
            result = client.post(review, json=payload)
            assert result.status_code == 200 and result.json()["data"] == []
            assert result.json()["request_id"]
            assert "no-store" in result.headers["cache-control"]
            current = replace(buyer, must_change_password=True)
            assert client.post(review, json=payload).status_code == 403
        async with database.read_snapshot() as session:
            assert before == await session.scalar(count)
    finally:
        await database.dispose()
