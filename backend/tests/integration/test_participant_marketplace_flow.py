"""Participant marketplace purchase materializes into visible exchange obligations."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from cooperative_clearing.api.dependencies import get_principal
from cooperative_clearing.api.participant import participant_dashboard
from cooperative_clearing.cli import initialize_node, seed_demo
from cooperative_clearing.main import create_app
from cooperative_clearing.modules.clearing.application.audit import check_local_cycle
from cooperative_clearing.modules.clearing.application.demo import _deal, _principal
from cooperative_clearing.modules.clearing.application.early_warning import payment_review
from cooperative_clearing.modules.clearing.application.service import ClearingService
from cooperative_clearing.modules.clearing.domain.engine import ClearingInputEntry, RoundingMode
from cooperative_clearing.modules.clearing.infrastructure.models import (
    ClearingCycle,
    ClearingPolicy,
    ClearingStatement,
)
from cooperative_clearing.modules.exchange.infrastructure.models import (
    Deal,
    LogisticsOrder,
    Obligation,
)
from cooperative_clearing.modules.federation.application.discovery import DiscoveryService
from cooperative_clearing.modules.federation.application.reciprocity import alternatives
from cooperative_clearing.modules.federation.domain.discovery import SearchMode
from cooperative_clearing.modules.identity.application.bootstrap import stable_id
from cooperative_clearing.modules.identity.domain.types import Principal, RoleCode, RoleGrant
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.infrastructure.database import Database


def _upload_evidence(
    client: TestClient,
    cooperative_id: UUID,
    kind: str,
    content: bytes,
) -> str:
    intent = client.post(
        "/api/v1/evidence/upload-intents",
        headers={"Idempotency-Key": f"participant-evidence-{uuid4()}"},
        json={
            "cooperative_id": str(cooperative_id),
            "expected_sha256": sha256(content).hexdigest(),
            "expected_size": len(content),
            "mime_type": "text/plain",
            "kind": kind,
            "original_name": f"{kind.lower()}.txt",
            "access_scope": "COOPERATIVE",
        },
    )
    assert intent.status_code == 201, intent.text
    evidence_id = intent.json()["data"]["object_id"]
    stored = client.put(
        f"/api/v1/evidence/upload-intents/{evidence_id}/content",
        content=content,
        headers={"Content-Type": "text/plain"},
    )
    assert stored.status_code == 200, stored.text
    return str(evidence_id)


async def _considerations(
    database: Database, settings: Settings, cooperative_id: UUID, intent_id: str
) -> list[ClearingInputEntry]:
    async with database.session() as session:
        deal_id = await session.scalar(
            select(Deal.id).where(Deal.source_purchase_intent_id == UUID(intent_id))
        )
        assert deal_id is not None
        unit = (
            await session.execute(
                select(UnitOfMeasure).where(
                    UnitOfMeasure.cooperative_id == cooperative_id, UnitOfMeasure.code == "COOP"
                )
            )
        ).scalar_one()
        policy = ClearingPolicy(valuation_unit_id=unit.id, decimal_scale=unit.decimal_scale)
        cycle = ClearingCycle(
            cooperative_id=cooperative_id, period_end=datetime(2040, 1, 1, tzinfo=UTC)
        )
        entries = await ClearingService(settings)._collect_input_entries(session, cycle, policy)
        keys = {
            str(k)
            for k in await session.scalars(
                select(Obligation.id).where(Obligation.deal_id == deal_id)
            )
        }
        return [entry for entry in entries if entry.obligation_id in keys]


async def _verify_purchase_cycle(
    database: Database,
    settings: Settings,
    cooperative_id: UUID,
    buyer: Principal,
    purchase: ClearingInputEntry,
    expected: Decimal,
    product_code: str,
) -> None:
    """Use real exchange and clearing commands, then roll back the test scenario."""
    key = uuid4().hex
    operator = _principal(
        "registrar",
        stable_id("member", "demo-member-anna"),
        cooperative_id,
        (
            ("bootstrap-role", "registrar:COOPERATIVE_ADMIN", RoleCode.COOPERATIVE_ADMIN),
            ("demo-role", "registrar:CLEARING_OPERATOR", RoleCode.CLEARING_OPERATOR),
        ),
    )
    controller = _principal(
        "security",
        stable_id("member", "demo-member-elena"),
        cooperative_id,
        (("demo-role", "security:CLEARING_CONTROLLER", RoleCode.CLEARING_CONTROLLER),),
    )
    finalizer = _principal(
        "auditor",
        stable_id("member", "demo-member-pavel"),
        cooperative_id,
        (("demo-role", "auditor:CLEARING_FINALIZER", RoleCode.CLEARING_FINALIZER),),
    )
    service = ClearingService(settings)
    async with database.session() as session:
        assert buyer.member_id is not None and operator.member_id is not None
        with patch(
            "cooperative_clearing.modules.clearing.application.demo.datetime",
            return_value=datetime.now(UTC) - timedelta(days=1),
        ):
            await _deal(
                session,
                settings,
                operator,
                buyer,
                cooperative_id,
                UUID(purchase.unit_id),
                operator.member_id,
                buyer.member_id,
                "Confirmed counterclaim",
                Decimal(1000),
                key,
            )
        proposal = await service.propose_policy(
            session,
            principal=operator,
            cooperative_id=cooperative_id,
            valuation_unit_id=UUID(purchase.unit_id),
            decimal_scale=2,
            rounding_mode=RoundingMode.DOWN,
            minimum_operation=Decimal("0.01"),
            max_iterations=1000,
            max_cycle_length=6,
            dispute_window_seconds=0,
            required_approvals=1,
            liquidity_order=("A", "B", "C", "D", "E", "UNASSESSED"),
            idempotency_key=key + "-policy",
            request_id=None,
        )
        await service.approve_policy(
            session,
            principal=controller,
            policy_id=proposal.object_id,
            expected_version=1,
            idempotency_key=key + "-accept",
            request_id=None,
        )
        policy = await session.get(ClearingPolicy, proposal.object_id)
        assert policy is not None
        discovery = DiscoveryService(settings)
        candidates = await discovery.search(
            session,
            mode=SearchMode.DIRECT,
            product_code=product_code,
            quantity=Decimal(1),
            unit_code="HOUR",
            valuation_unit="COOP",
            destination_region="EAST-DISTRICT",
            maximum_age_seconds=604800,
            trusted_node_codes=[],
            required_certificates=[],
            quality_minimum="A",
            maximum_goods_cost=None,
            maximum_landed_cost=None,
            latest_delivery=None,
            top_k=20,
        )
        assert len(candidates) == 1
        hints = await alternatives(session, discovery, buyer, candidates, Decimal(1))
        assert len(hints) == 1
        assert hints[0].local_orders_28d == hints[0].supplier_orders_28d == 1
        assert hints[0].additional_offset == 10 and hints[0].remaining_cost == 0
        # Even a full hypothetical offset must pass limits on the gross purchase.
        with patch(
            "cooperative_clearing.modules.risk.application.trade.approved_limits",
            return_value=dict.fromkeys(
                ("debt", "receivables", "related_debt", "related_receivables"), Decimal(0)
            ),
        ):
            assert not await alternatives(session, discovery, buyer, candidates, Decimal(1))
        # One of four units is already committed. Catalog stock alone overstates capacity.
        assert not await alternatives(session, discovery, buyer, candidates, Decimal(4))
        risk = await payment_review(
            session,
            policy,
            horizon_days=10,
            buffer=Decimal(0),
            stop_member=None,
            stop_largest=False,
        )
        assert risk.report.delayed >= 1000
        assert risk.unconfirmed >= 10 - expected
        assert not session.dirty and not session.new
        counter = (
            await session.execute(
                select(Obligation).where(
                    Obligation.description == "Confirmed counterclaim",
                    Obligation.debtor_member_id == operator.member_id,
                    Obligation.creditor_member_id == buyer.member_id,
                )
            )
        ).scalar_one()
        counter.status = "DISPUTED"
        await session.flush()
        assert not await alternatives(session, discovery, buyer, candidates, Decimal(1))
        counter.status = "ACTIVE"
        await session.flush()
        created = await service.create_cycle(
            session,
            principal=operator,
            cooperative_id=cooperative_id,
            policy_id=policy.id,
            cycle_code=f"PURCHASE-{key}",
            period_start=datetime(2035, 1, 1, tzinfo=UTC),
            period_end=datetime(2035, 1, 8, tzinfo=UTC),
            idempotency_key=key + "-cycle",
            request_id=None,
        )
        for version, command in enumerate(
            (service.collect, service.freeze_input, service.preview), 1
        ):
            await command(
                session,
                principal=operator,
                cycle_id=created.object_id,
                expected_version=version,
                idempotency_key=f"{key}-{version}",
                request_id=None,
            )
        cycle = await session.get(ClearingCycle, created.object_id)
        assert cycle is not None and cycle.input_hash and cycle.result_hash
        await service.approve_preview(
            session,
            principal=controller,
            cycle_id=cycle.id,
            expected_version=4,
            input_hash=cycle.input_hash,
            result_hash=cycle.result_hash,
            idempotency_key=key + "-approve",
            request_id=None,
        )
        await service.mark_ready(
            session,
            principal=finalizer,
            cycle_id=cycle.id,
            expected_version=5,
            idempotency_key=key + "-ready",
            request_id=None,
        )
        await service.finalize(
            session,
            principal=finalizer,
            cycle_id=cycle.id,
            expected_version=6,
            result_hash=cycle.result_hash,
            idempotency_key=key + "-final",
            request_id=None,
        )
        await service.reconcile(
            session,
            principal=finalizer,
            cycle_id=cycle.id,
            expected_version=7,
            idempotency_key=key + "-reconcile",
            request_id=None,
        )
        await check_local_cycle(session, cycle, policy)
        statement = await session.scalar(
            select(ClearingStatement).where(
                ClearingStatement.cycle_id == cycle.id,
                ClearingStatement.member_id == buyer.member_id,
            )
        )
        assert statement is not None
        lines = statement.statement_payload["entries"]
        assert isinstance(lines, list)
        line = next(row for row in lines if row["obligation_id"] == purchase.obligation_id)
        assert Decimal(line["recognized"]) == Decimal(line["cleared_amount"]) == expected
        assert Decimal(line["conditional"]) == 10 - expected
        assert Decimal(line["amount_after"]) == 0
        obligation = await session.get(Obligation, UUID(purchase.obligation_id))
        assert obligation is not None and obligation.quantity_cleared == expected
        assert obligation.status != "CLOSED"
        await session.rollback()


async def _check_dashboard_page(
    database: Database,
    buyer: Principal,
    original: ClearingInputEntry,
) -> None:
    # Synthetic read-model fixture only. The session is rolled back before any
    # exchange command runs, so no synthetic obligation can reach clearing.
    async with database.session() as session:
        row = await session.get(Obligation, UUID(original.obligation_id))
        assert row is not None
        alternative = await session.scalar(
            select(UnitOfMeasure).where(
                UnitOfMeasure.cooperative_id == row.cooperative_id,
                UnitOfMeasure.code == "DEMO_SHARE",
            )
        )
        assert alternative is not None and alternative.id != row.unit_id
        template = {
            column.name: getattr(row, column.name) for column in Obligation.__table__.columns
        }
        with patch.object(database, "read_snapshot", return_value=nullcontext(session)):
            before = (await participant_dashboard(buyer, database, Response())).data[
                "exchange_positions"
            ]
            assert isinstance(before, list)
            previous = {p["unit_id"]: Decimal(p["expected_outgoing"]) for p in before}
            final_id = uuid4()
            for index in range(201):
                closed = index < 200
                session.add(
                    Obligation(
                        **{
                            **template,
                            "id": uuid4() if closed else final_id,
                            "sequence_no": index + 100,
                            "unit_id": row.unit_id if closed else alternative.id,
                            "quantity_total": Decimal(3),
                            "quantity_fulfilled": Decimal(3 if closed else 0),
                            "status": "FULFILLED" if closed else "ACTIVE",
                            "due_at": datetime(2020 if closed else 2035, 1, 1, tzinfo=UTC),
                        }
                    )
                )
            await session.flush()
            dashboard = (await participant_dashboard(buyer, database, Response())).data
            obligations = dashboard["obligations"]
            assert isinstance(obligations, list) and len(obligations) == 200
            assert str(final_id) in {item["id"] for item in obligations}
            positions = dashboard["exchange_positions"]
            assert isinstance(positions, list)
            current = {p["unit_id"]: Decimal(p["expected_outgoing"]) for p in positions}
            assert current[str(alternative.id)] == previous.get(str(alternative.id), Decimal(0)) + 3
            assert current[str(row.unit_id)] == previous[str(row.unit_id)]
        await session.rollback()


@pytest.mark.integration
async def test_local_purchase_becomes_deal_and_is_visible_to_both_participants() -> None:
    settings = Settings(service_name="participant-marketplace-integration")
    await initialize_node(settings)
    await seed_demo(settings)
    database = Database.from_settings(settings)
    cooperative_id = stable_id("cooperative", settings.node_code)
    try:
        buyer = Principal(
            user_id=stable_id("demo-user", "farmer"),
            session_id=uuid4(),
            login="farmer",
            member_id=stable_id("member", "demo-member-ivan"),
            must_change_password=False,
            roles=(
                RoleGrant(
                    stable_id("demo-role", "farmer:EXCHANGE_PARTICIPANT"),
                    RoleCode.EXCHANGE_PARTICIPANT,
                    cooperative_id,
                ),
            ),
        )
        seller = Principal(
            user_id=stable_id("bootstrap-user", "registrar"),
            session_id=uuid4(),
            login="registrar",
            member_id=stable_id("member", "demo-member-anna"),
            must_change_password=False,
            roles=(
                RoleGrant(
                    stable_id("bootstrap-role", "registrar:NODE_BUSINESS_OPERATOR"),
                    RoleCode.NODE_BUSINESS_OPERATOR,
                    None,
                ),
            ),
        )

        async def as_buyer() -> Principal:
            return buyer

        async def as_seller() -> Principal:
            return seller

        farmer = Principal(
            user_id=stable_id("demo-user", "farmer"),
            session_id=uuid4(),
            login="farmer",
            member_id=stable_id("member", "demo-member-ivan"),
            must_change_password=False,
            roles=(
                RoleGrant(
                    stable_id("demo-role", "farmer:EXCHANGE_PARTICIPANT"),
                    RoleCode.EXCHANGE_PARTICIPANT,
                    cooperative_id,
                ),
            ),
        )

        async def as_farmer() -> Principal:
            return farmer

        carrier = Principal(
            user_id=stable_id("bootstrap-user", "security"),
            session_id=uuid4(),
            login="security",
            member_id=stable_id("member", "demo-member-elena"),
            must_change_password=False,
            roles=(
                RoleGrant(
                    stable_id("demo-role", "security:LOGISTICS_OPERATOR"),
                    RoleCode.LOGISTICS_OPERATOR,
                    cooperative_id,
                ),
            ),
        )

        async def as_carrier() -> Principal:
            return carrier

        other_carrier = Principal(
            user_id=uuid4(),
            session_id=uuid4(),
            login="other-carrier",
            member_id=uuid4(),
            must_change_password=False,
            roles=(RoleGrant(uuid4(), RoleCode.LOGISTICS_OPERATOR, cooperative_id),),
        )

        async def as_other_carrier() -> Principal:
            return other_carrier

        app = create_app(settings)
        app.dependency_overrides[get_principal] = as_buyer
        with TestClient(app) as client:
            service_now = datetime.now(UTC).replace(microsecond=0)
            app.dependency_overrides[get_principal] = as_seller
            service_product_code = f"SERVICE.COMPUTER.REPAIR.TEST.{uuid4()}"
            service_offer = client.post(
                "/api/v1/federation/offers/publish",
                headers={"Idempotency-Key": f"participant-service-{uuid4()}"},
                json={
                    "seller_ref": str(seller.member_id),
                    "product_code": service_product_code,
                    "description": "Computer repair",
                    "quality_grade": "A",
                    "certificate_refs": [],
                    "quantity_available": "4.000",
                    "quantity_is_band": False,
                    "unit_code": "HOUR",
                    "unit_scale": 3,
                    "minimum_batch": "1.000",
                    "divisible": True,
                    "origin_region": "EAST-DISTRICT",
                    "origin_precision": "DISTRICT",
                    "availability_from": (service_now - timedelta(minutes=1)).isoformat(),
                    "availability_until": (service_now + timedelta(days=7)).isoformat(),
                    "fulfillment_deadline": (service_now + timedelta(days=6)).isoformat(),
                    "unit_price": "10.00",
                    "mandatory_fee_per_unit": "0",
                    "valuation_unit": "COOP",
                    "price_policy_version": "MARKET-UI-V1",
                    "handling_requirements": {"offer_kind": "SERVICE"},
                    "counterparty_policy": {},
                    "geography_policy": {},
                    "guarantee_terms": {},
                    "source_mode": "DIRECT",
                    "node_sequence": 1,
                    "signed_at": service_now.isoformat(),
                    "valid_until": (service_now + timedelta(days=7)).isoformat(),
                },
            )
            assert service_offer.status_code == 201, service_offer.text

            app.dependency_overrides[get_principal] = as_buyer
            service_search = client.post(
                "/api/v1/federation/catalog/search",
                json={
                    "mode": "DIRECT",
                    "product_code": service_product_code,
                    "quantity": "1",
                    "unit_code": "HOUR",
                    "valuation_unit": "COOP",
                    "destination_region": "EAST-DISTRICT",
                    "maximum_age_seconds": 604800,
                    "quality_minimum": "A",
                    "top_k": 20,
                },
            )
            assert service_search.status_code == 200, service_search.text
            service_candidate = service_search.json()["data"][0]
            assert service_candidate["quote"] is not None
            assert Decimal(service_candidate["goods_cost"]) == Decimal("10")
            assert Decimal(service_candidate["logistics_cost"]) == Decimal("0")
            assert Decimal(service_candidate["landed_cost"]) == Decimal("10")
            assert service_candidate["cost_status"] == "CONFIRMED"
            service_intent = client.post(
                "/api/v1/federation/purchase-intents",
                headers={"Idempotency-Key": f"participant-service-intent-{uuid4()}"},
                json={
                    "offer_record_id": service_candidate["offer"]["record_id"],
                    "quote_record_id": service_candidate["quote"]["record_id"],
                    "quantity": "1",
                    "destination_region": "EAST-DISTRICT",
                    "delivery_address_text": "12 Farm Road, Barn 2",
                    "delivery_contact_name": "John Buyer",
                    "delivery_contact_phone": "+1 555 010 2000",
                    "delivery_instructions": "Call at the gate",
                    "max_landed_cost": service_candidate["landed_cost"],
                    "expires_at": (datetime.now(UTC) + timedelta(minutes=30)).isoformat(),
                },
            )
            assert service_intent.status_code == 201, service_intent.text
            search = client.post(
                "/api/v1/federation/catalog/search",
                json={
                    "mode": "DIRECT",
                    "product_code": "NAIL.STEEL.100MM",
                    "quantity": "100",
                    "unit_code": "PCS",
                    "valuation_unit": "COOP",
                    "destination_region": "EAST-DISTRICT",
                    "maximum_age_seconds": 604800,
                    "quality_minimum": "A",
                    "top_k": 20,
                },
            )
            assert search.status_code == 200, search.text
            candidate = next(
                item
                for item in search.json()["data"]
                if item["offer"]["home_node_code"] == settings.node_code
            )
            assert "pickup_address_text" not in candidate["offer"]
            assert "pickup_contact_phone" not in candidate["offer"]
            now = datetime.now(UTC)
            logistics_destination = f"LOGISTICS-TEST-{uuid4()}"
            app.dependency_overrides[get_principal] = as_carrier
            quote = client.post(
                "/api/v1/federation/logistics/quotes",
                headers={"Idempotency-Key": f"participant-logistics-quote-{uuid4()}"},
                json={
                    "offer_record_id": candidate["offer"]["record_id"],
                    "carrier_ref": "TEST-CARRIER",
                    "destination_region": logistics_destination,
                    "route_legs": [
                        {
                            "from": candidate["offer"]["origin_region"],
                            "to": logistics_destination,
                            "mode": "TRUCK",
                        }
                    ],
                    "custody_transfers": 1,
                    "capacity": "100",
                    "cost_components": {"transport": "7", "handling": "1"},
                    "cost_status": "CONFIRMED",
                    "delivery_from": (now + timedelta(hours=2)).isoformat(),
                    "delivery_until": (now + timedelta(days=2)).isoformat(),
                    "liability_limit": "100",
                    "assumptions": [],
                    "signed_at": now.isoformat(),
                    "valid_until": (now + timedelta(days=7)).isoformat(),
                },
            )
            assert quote.status_code == 201, quote.text
            my_quotes = client.get("/api/v1/federation/logistics/quotes/mine")
            assert my_quotes.status_code == 200, my_quotes.text
            assert any(
                item["destination_region"] == logistics_destination
                for item in my_quotes.json()["data"]
            )

            app.dependency_overrides[get_principal] = as_buyer
            logistics_search = client.post(
                "/api/v1/federation/catalog/search",
                json={
                    "mode": "DIRECT",
                    "product_code": "NAIL.STEEL.100MM",
                    "quantity": "100",
                    "unit_code": "PCS",
                    "valuation_unit": "COOP",
                    "destination_region": logistics_destination,
                    "maximum_age_seconds": 604800,
                    "quality_minimum": "A",
                    "top_k": 20,
                },
            )
            assert logistics_search.status_code == 200, logistics_search.text
            candidate = next(
                item
                for item in logistics_search.json()["data"]
                if item["offer"]["record_id"] == candidate["offer"]["record_id"]
            )
            intent = client.post(
                "/api/v1/federation/purchase-intents",
                headers={"Idempotency-Key": f"participant-intent-{uuid4()}"},
                json={
                    "offer_record_id": candidate["offer"]["record_id"],
                    "quote_record_id": candidate["quote"]["record_id"],
                    "quantity": "100",
                    "destination_region": logistics_destination,
                    "delivery_address_text": "12 Farm Road, Barn 2",
                    "delivery_contact_name": "John Buyer",
                    "delivery_contact_phone": "+1 555 010 2000",
                    "delivery_instructions": "Call at the gate",
                    "max_landed_cost": "100",
                    "expires_at": (now + timedelta(minutes=30)).isoformat(),
                },
            )
            assert intent.status_code == 201, intent.text
            intent_id = intent.json()["data"]["object_id"]
            reserved_positions = client.get("/api/v1/participant/dashboard").json()["data"][
                "trade_positions"
            ]
            before_commit = next(row for row in reserved_positions if row["unit"] == "COOP")
            assert Decimal(before_commit["debt"]) > 0
            reserve_until = (now + timedelta(minutes=20)).isoformat()
            for kind in ("goods", "logistics"):
                reserved = client.post(
                    f"/api/v1/federation/purchase-intents/{intent_id}/reserve-{kind}",
                    headers={"Idempotency-Key": f"participant-{kind}-{uuid4()}"},
                    json={"expires_at": reserve_until},
                )
                assert reserved.status_code == 201, reserved.text

            listed = client.get("/api/v1/federation/purchase-intents")
            prepared = next(item for item in listed.json()["data"] if item["id"] == intent_id)
            committed = client.post(
                f"/api/v1/federation/purchase-intents/{intent_id}/commit",
                headers={"Idempotency-Key": f"participant-commit-{uuid4()}"},
                json={
                    "summary_hash": prepared["summary_hash"],
                    "expected_version": prepared["version"],
                },
            )
            assert committed.status_code == 201, committed.text

            replay = client.post(
                f"/api/v1/federation/purchase-intents/{intent_id}/materialize-deal"
            )
            assert replay.status_code == 201, replay.text
            assert replay.json()["data"]["replayed"] is True
            deal_id = replay.json()["data"]["object_id"]

            app.dependency_overrides[get_principal] = as_carrier
            carrier_orders = client.get("/api/v1/exchange/logistics-orders")
            assert carrier_orders.status_code == 200, carrier_orders.text
            assigned_order = max(
                (
                    item
                    for item in carrier_orders.json()["data"]
                    if item["destination_text"] == "12 Farm Road, Barn 2"
                    and Decimal(item["quantity"]) == Decimal("100")
                ),
                key=lambda item: item["created_at"],
            )
            assert assigned_order["origin_text"] == "Demo Farm, 12 Field Road, loading gate"
            assert assigned_order["origin_contact_name"] == "Demo Seller"
            assert assigned_order["origin_contact_phone"] == "+1 555 010 1000"
            assert assigned_order["destination_text"] == "12 Farm Road, Barn 2"
            assert assigned_order["destination_contact_name"] == "John Buyer"
            assert assigned_order["destination_contact_phone"] == "+1 555 010 2000"
            assert assigned_order["destination_instructions"] == "Call at the gate"

            app.dependency_overrides[get_principal] = as_other_carrier
            unrelated_orders = client.get("/api/v1/exchange/logistics-orders")
            assert unrelated_orders.status_code == 200, unrelated_orders.text
            assert assigned_order["id"] not in {
                item["id"] for item in unrelated_orders.json()["data"]
            }

            app.dependency_overrides[get_principal] = as_carrier
            accepted_order = client.post(
                f"/api/v1/exchange/logistics-orders/{assigned_order['id']}/accept",
                headers={"Idempotency-Key": f"participant-logistics-accept-{uuid4()}"},
                json={"evidence_ids": [], "expected_version": 1},
            )
            assert accepted_order.status_code == 200, accepted_order.text

            pickup_evidence_id = _upload_evidence(
                client,
                cooperative_id,
                "LOGISTICS_PICKUP_ACT",
                b"carrier pickup record",
            )
            picked_up = client.post(
                f"/api/v1/exchange/logistics-orders/{assigned_order['id']}/pickup",
                headers={"Idempotency-Key": f"participant-logistics-pickup-{uuid4()}"},
                json={"evidence_ids": [pickup_evidence_id], "expected_version": 2},
            )
            assert picked_up.status_code == 200, picked_up.text
            delivery_evidence_id = _upload_evidence(
                client,
                cooperative_id,
                "LOGISTICS_DELIVER_ACT",
                b"carrier delivery record",
            )
            delivered = client.post(
                f"/api/v1/exchange/logistics-orders/{assigned_order['id']}/deliver",
                headers={"Idempotency-Key": f"participant-logistics-deliver-{uuid4()}"},
                json={"evidence_ids": [delivery_evidence_id], "expected_version": 3},
            )
            assert delivered.status_code == 200, delivered.text

            app.dependency_overrides[get_principal] = as_buyer
            buyer_dashboard = client.get("/api/v1/participant/dashboard")
            assert buyer_dashboard.status_code == 200, buyer_dashboard.text
            buyer_data = buyer_dashboard.json()["data"]
            assert buyer_data["profile"]["display_name"] == "Ivan Milkman"
            assert buyer_data["memberships"][0]["cooperative_name"]
            assert buyer_data["purchases"][0]["id"] == intent_id
            assert buyer_data["purchases"][0]["valuation_unit"] == "COOP"
            after_commit = next(
                row for row in buyer_data["trade_positions"] if row["unit"] == "COOP"
            )
            assert Decimal(before_commit["debt"]) == Decimal(after_commit["debt"])
            payment = next(
                row
                for row in buyer_data["obligations"]
                if row["deal_id"] == deal_id and row["subject_type"] == "OTHER"
            )
            assert payment["creditor_name"]
            assert payment["settlement"]["reason"] == "NO_ACCEPTED_BALANCE"
            assert Decimal(payment["settlement"]["eligible_amount"]) == 0
            assert Decimal(payment["settlement"]["conditional"]) == Decimal(
                payment["quantity_total"]
            )
            premature = client.post(
                f"/api/v1/exchange/obligations/{payment['id']}/fulfillments",
                headers={"Idempotency-Key": f"premature-{uuid4()}"},
                json={
                    "quantity": "0.01",
                    "quality_claim": "Premature payment",
                    "location_text": "Local account",
                    "performed_at": datetime.now(UTC).isoformat(),
                    "evidence_ids": [],
                    "expected_version": payment["version"],
                },
            )
            assert (
                premature.status_code == 409
                and "PAYMENT_EXCEEDS_ACCEPTED_BALANCE" in premature.text
            ), premature.text
            buyer_positions = buyer_data["exchange_positions"]
            assert any(
                p["unit_code"] == "COOP" and Decimal(p["expected_outgoing"]) > 0
                for p in buyer_positions
            )
            assert len(buyer_positions) == len(
                {(p["cooperative_id"], p["unit_id"]) for p in buyer_positions}
            )
            assert {item["direction"] for item in buyer_data["obligations"]} == {
                "OWE",
                "RECEIVE",
            }

            app.dependency_overrides[get_principal] = as_seller
            seller_dashboard = client.get("/api/v1/participant/dashboard")
            assert seller_dashboard.status_code == 200, seller_dashboard.text
            seller_data = seller_dashboard.json()["data"]
            assert seller_data["shares"]["account_missing"] is False
            guarantee = next(
                row
                for row in seller_data["shares"]["accounts"]
                if row["contour"] == "GUARANTEE" and row["denomination"] == "DEMO_SHARE"
            )
            assert Decimal(guarantee["reserved"]) == 15
            assert Decimal(guarantee["executed_not_settled"]) == 15
            assert Decimal(guarantee["available"]) == 30
            assert seller_data["offers"]
            assert seller_data["sales"][0]["id"] == intent_id
            assert seller_data["sales"][0]["valuation_unit"] == "COOP"
            seller_positions = seller_data["exchange_positions"]
            assert any(
                p["unit_code"] == "COOP" and Decimal(p["expected_incoming"]) > 0
                for p in seller_positions
            )
            assert len(seller_positions) == len(
                {(p["cooperative_id"], p["unit_id"]) for p in seller_positions}
            )
            product_obligation = next(
                item
                for item in seller_data["obligations"]
                if item["deal_id"] == deal_id and item["subject_type"] == "PRODUCT"
            )
            assert product_obligation["direction"] == "OWE"
            assert product_obligation["fulfillment_place"] == "12 Farm Road, Barn 2"

            handover_evidence_id = _upload_evidence(
                client,
                cooperative_id,
                "FULFILLMENT_ACT",
                b"seller handover record",
            )
            submitted = client.post(
                f"/api/v1/exchange/obligations/{product_obligation['id']}/fulfillments",
                headers={"Idempotency-Key": f"participant-handover-{uuid4()}"},
                json={
                    "quantity": "100",
                    "quality_claim": "Handed over in the agreed quantity and condition",
                    "location_text": product_obligation["fulfillment_place"],
                    "performed_at": datetime.now(UTC).isoformat(),
                    "logistics_order_id": assigned_order["id"],
                    "evidence_ids": [handover_evidence_id],
                    "expected_version": product_obligation["version"],
                },
            )
            assert submitted.status_code == 409, submitted.text
            assert submitted.json()["error"]["code"] == "FULFILLMENT_SOURCE_REQUIRED"

            app.dependency_overrides[get_principal] = as_farmer
            farmer_dashboard = client.get("/api/v1/participant/dashboard")
            assert farmer_dashboard.status_code == 200, farmer_dashboard.text
            farmer_data = farmer_dashboard.json()["data"]
            assert farmer_data["profile"]["login"] == "farmer"
            assert farmer_data["memberships"][0]["member_number"] == "D-0007"
            # Primary capital and guarantee capacity cannot be added, even in one denomination.
            assert farmer_data["shares"]["total_balance"] is None
            assert farmer_data["shares"]["available"] is None
            assert farmer_data["shares"]["protected"] is None
            primary = next(
                account
                for account in farmer_data["shares"]["accounts"]
                if account["contour"] == "PRIMARY"
            )
            assert Decimal(primary["balance"]) == 5 and Decimal(primary["available"]) == 5
            guarantee_account = next(
                account
                for account in farmer_data["shares"]["accounts"]
                if account["contour"] == "GUARANTEE"
            )
            assert Decimal(guarantee_account["balance"]) == 50
            assert Decimal(guarantee_account["available"]) == 40
            assert Decimal(guarantee_account["protected"]) == 10
            assert (
                guarantee_account["sources"][0]["source_reference"]
                == "DEMO-SHARE-REGISTER-FARMER-V1"
            )
            assert any(
                offer["description"] == "Farm milk offered by the ordinary demo member"
                for offer in farmer_data["offers"]
            )
            # A delivery mark and the purchase commitment cannot settle either line.
            unopened = await _considerations(database, settings, cooperative_id, intent_id)
            assert len(unopened) == 2
            assert all(not row.eligible and row.amount == 0 for row in unopened)
            assert {row.exclusion_reason for row in unopened} == {
                "NO_ACCEPTED_BALANCE",
                "DELIVERY_ACCEPTANCE_REQUIRED",
            }

            service_id = service_intent.json()["data"]["object_id"]
            for kind in ("goods", "logistics"):
                reserve = client.post(
                    f"/api/v1/federation/purchase-intents/{service_id}/reserve-{kind}",
                    headers={"Idempotency-Key": f"service-{kind}-{uuid4()}"},
                    json={"expires_at": reserve_until},
                )
                assert reserve.status_code == 201, reserve.text
            listed = client.get("/api/v1/federation/purchase-intents")
            info = next(row for row in listed.json()["data"] if row["id"] == service_id)
            commit = client.post(
                f"/api/v1/federation/purchase-intents/{service_id}/commit",
                headers={"Idempotency-Key": f"service-commit-{uuid4()}"},
                json={"summary_hash": info["summary_hash"], "expected_version": info["version"]},
            )
            assert commit.status_code == 201, commit.text
            before = await _considerations(database, settings, cooperative_id, service_id)
            assert len(before) == 1 and not before[0].eligible
            assert before[0].settlement_basis is not None
            source_id = before[0].settlement_basis.source_id
            app.dependency_overrides[get_principal] = as_seller
            act = _upload_evidence(client, cooperative_id, "FULFILLMENT_ACT", b"service completed")
            submitted = client.post(
                f"/api/v1/exchange/obligations/{source_id}/fulfillments",
                headers={"Idempotency-Key": f"service-submit-{uuid4()}"},
                json={
                    "quantity": "1",
                    "quality_claim": "Service provided",
                    "location_text": "Service desk",
                    "performed_at": datetime.now(UTC).isoformat(),
                    "evidence_ids": [act],
                    "expected_version": 1,
                },
            )
            assert submitted.status_code == 201, submitted.text
            waiting = await _considerations(database, settings, cooperative_id, service_id)
            await _verify_purchase_cycle(
                database,
                settings,
                cooperative_id,
                buyer,
                waiting[0],
                Decimal(0),
                service_product_code,
            )
            assert waiting[0].amount == 0
            app.dependency_overrides[get_principal] = as_buyer
            receipt = _upload_evidence(
                client, cooperative_id, "ACCEPTANCE_ACT", b"accepted 70 percent"
            )
            submission_id = submitted.json()["data"]["object_id"]
            acceptance_key = f"service-accept-{uuid4()}"
            for _ in range(2):
                acceptance = client.post(
                    f"/api/v1/exchange/fulfillments/{submission_id}/acceptance",
                    headers={"Idempotency-Key": acceptance_key},
                    json={
                        "accepted_quantity": "0.70",
                        "quality_status": "Partially accepted",
                        "notes": "Remaining work still required",
                        "evidence_ids": [receipt],
                        "expected_fulfillment_version": 1,
                        "expected_obligation_version": 2,
                    },
                )
                assert acceptance.status_code == 201, acceptance.text
            accepted = await _considerations(database, settings, cooperative_id, service_id)
            assert accepted[0].eligible and accepted[0].amount == 7
            partial = next(
                row["settlement"]
                for row in client.get("/api/v1/participant/dashboard").json()["data"]["obligations"]
                if row["id"] == accepted[0].obligation_id
            )
            assert Decimal(partial["recognized"]) == 7
            assert Decimal(partial["conditional"]) == 3
            assert Decimal(partial["outstanding"]) == 7
            await _check_dashboard_page(database, buyer, accepted[0])
            assert accepted[0].settlement_basis is not None
            assert len(accepted[0].settlement_basis.receipts) == 1
            await _verify_purchase_cycle(
                database,
                settings,
                cooperative_id,
                buyer,
                accepted[0],
                Decimal(7),
                service_product_code,
            )

        async with database.session() as session:
            deal = await session.get(Deal, deal_id)
            assert deal is not None
            assert str(deal.source_purchase_intent_id) == intent_id
            obligation_count = await session.scalar(
                select(func.count()).select_from(Obligation).where(Obligation.deal_id == deal.id)
            )
            assert obligation_count == 3
            logistics_order = (
                await session.execute(
                    select(LogisticsOrder).where(
                        LogisticsOrder.obligation_id.in_(
                            select(Obligation.id).where(Obligation.deal_id == deal.id)
                        )
                    )
                )
            ).scalar_one()
            assert logistics_order.status == "DELIVERED"
            assert logistics_order.quantity == Decimal("100")
            assert logistics_order.origin_text == "Demo Farm, 12 Field Road, loading gate"
            assert logistics_order.destination_text == "12 Farm Road, Barn 2"
            product_obligation_row = await session.scalar(
                select(Obligation).where(
                    Obligation.deal_id == deal.id,
                    Obligation.subject_type == "PRODUCT",
                )
            )
            assert product_obligation_row is not None
            assert product_obligation_row.status == "ACTIVE"
            assert product_obligation_row.quantity_fulfilled == Decimal("0")
    finally:
        await database.dispose()
