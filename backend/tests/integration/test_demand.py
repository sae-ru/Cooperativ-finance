"""Signed local quotes and actual overdue principal, in a read-only planning snapshot."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from cooperative_clearing.api.dependencies import get_principal
from cooperative_clearing.main import create_app
from cooperative_clearing.modules.exchange.infrastructure.models import Obligation
from cooperative_clearing.modules.identity.domain.types import RoleCode, RoleGrant
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.modules.risk.domain.types import risk_error
from tests.integration.test_federated_discovery_flow import _offer_body, _quote_body
from tests.integration.test_risk_flow import grant_role
from tests.integration.test_workout import debt_context


@pytest.mark.integration
async def test_private_demand_uses_signed_local_supply_and_keeps_original_contracts(
    tmp_path: Path,
) -> None:
    async with debt_context(tmp_path) as context:
        settings, db, coop, people, members, start, pid, oid, version, due, _ = context
        for actor in ("controller", "custodian_a", "custodian_b"):
            await grant_role(db, people, actor, RoleCode.EXCHANGE_PARTICIPANT, coop)
        await grant_role(db, people, "admin", RoleCode.LOGISTICS_OPERATOR, coop)
        app = create_app(settings)
        user = people["admin"]
        app.dependency_overrides[get_principal] = lambda: user
        url = f"/api/v1/risk/policies/{pid}/demand"
        with TestClient(app) as client:
            now = datetime.now(UTC)
            offer_ids = {}

            def publish(seller: str, grade: str = "A", volume: str = "6") -> str:
                nonlocal user
                user = people[seller]
                body = _offer_body(
                    offer_id=uuid4(),
                    now=now,
                    seller_ref="PRODUCER",
                    product_code="FRESH.TEST",
                    price="2.90",
                    source_mode="DIRECT",
                    node_sequence=1,
                )
                expiry = (now + timedelta(days=4)).isoformat()
                body.update(
                    valuation_unit="TEST_CREDIT",
                    quality_grade=grade,
                    quantity_available=volume,
                    availability_until=expiry,
                    valid_until=expiry,
                    fulfillment_deadline=(now + timedelta(days=3)).isoformat(),
                )
                response = client.post(
                    "/api/v1/federation/offers/publish",
                    json=body,
                    headers={"Idempotency-Key": str(uuid4())},
                )
                assert response.status_code == 201, response.text
                user = people["admin"]
                record = response.json()["data"]["object_id"]
                quote = _quote_body(offer_record_id=record, now=now, transport="0")
                quote.update(
                    valid_until=expiry,
                    delivery_from=(now + timedelta(days=2)).isoformat(),
                    delivery_until=(now + timedelta(days=3)).isoformat(),
                    capacity="10" if seller == "controller" else "6",
                    cost_components={"transport": "0"},
                )
                response = client.post(
                    "/api/v1/federation/logistics/quotes",
                    json=quote,
                    headers={"Idempotency-Key": str(uuid4())},
                )
                assert response.status_code == 201, response.text
                route = response.json()["data"]["object_id"]
                offer_ids[route] = record
                return route

            first = publish("controller", volume="15")
            other = publish("custodian_a")
            mismatch = publish("custodian_a", "B", "5")
            async with db.read_snapshot() as session:
                before = await session.scalar(select(func.count()).select_from(SignedEvent))
            buyer = str(members["custodian_b"])
            item = {
                "buyer_id": buyer,
                "original": first,
                "alternative": other,
                "quantity": "4",
                "spare": "4",
            }
            payload = {"orders": [item], "cash": {buyer: "12"}, "max_loss_bps": 10000}
            user = people["custodian_a"]
            assert client.get(url).status_code == 403
            assert client.post(url, json=payload).status_code == 403
            user = replace(
                people["risk"], roles=(RoleGrant(uuid4(), RoleCode.RISK_ADMIN, uuid4()),)
            )
            assert client.get(url).status_code == 404
            user = people["risk"]
            with patch(
                "cooperative_clearing.modules.risk.application.demand.datetime", wraps=datetime
            ) as clock:
                clock.now.return_value = start + timedelta(days=1, hours=1)
                catalog = client.get(url)
                assert catalog.status_code == 200 and "no-store" in catalog.headers["cache-control"]
                choices = catalog.json()["data"]["routes"]
                assert {r["id"] for r in choices} == {first, other, mismatch}
                assert {r["id"]: Decimal(r["free"]) for r in choices} == {
                    first: 10,
                    other: 6,
                    mismatch: 5,
                }
                result = client.post(url, json=payload)
                assert result.status_code == 200, result.text
                assert "no-store" in result.headers["cache-control"]
                plan = result.json()["data"]
                assert plan["best"]["chosen"] == ["1"]
                assert (
                    Decimal(plan["baseline"]["arrears"]) == 24
                    and Decimal(plan["best"]["arrears"]) == 12
                )
                assert Decimal(plan["best"]["lost"][str(members["controller"])]) == 12
                day = clock.now.return_value.date()
                recipe = {"machine": "M1", "day": 1, "minutes": "2", "parts": {"A": "1"}}
                production = {
                    "start": day.isoformat(),
                    "materials": [{"code": "A", "unit": "KG", "stock": "8", "price": "1"}],
                    "machines": [{"code": "M1", "day": 1, "minutes": 12, "rate": "0"}],
                    "jobs": {
                        "1": {"original": recipe, "alternative": {**recipe, "parts": {"A": "2"}}}
                    },
                }

                def calculate(changes):
                    return client.post(
                        url, json={**payload, "production": {**production, **changes}}
                    )

                long = calculate({})
                assert long.status_code == 200, long.text
                analysis = long.json()["data"]
                assert analysis["through"] == (day + timedelta(days=83)).isoformat()
                assert analysis["best"]["chosen"] == analysis["first_window"]["chosen"] == ["1"]
                plant = analysis["best"]["production"]
                assert Decimal(plant["total_cost"]) == 8 and Decimal(plant["margin"]) == 4
                assert [p["through"] for p in plant["periods"]] == [
                    (day + timedelta(days=n)).isoformat() for n in (27, 55, 83)
                ]
                assert all(Decimal(p["arrears"]) == 12 for p in plant["periods"])
                stock = production["materials"][0]
                assert calculate({"materials": [{**stock, "stock": "7"}]}).json()["data"][
                    "blocked"
                ] == {"material": 1}
                assert (
                    calculate({"materials": [{**stock, "lot_id": str(uuid4())}]}).status_code == 409
                )
                assert calculate({"materials": [{**stock, "stock": "3"}]}).status_code == 409
                assert (
                    calculate({"start": (day - timedelta(days=1)).isoformat()}).status_code == 409
                )
                assert calculate({"jobs": {}}).status_code == 422
                cycle_url = url.removesuffix("demand") + "cycle"
                terms = {
                    "materials": [stock],
                    "shift": production["machines"][0],
                    "job": recipe,
                    "restock": {"A": {"price": "1", "return_bps": 0, "lead_days": 2, "limit": "4"}},
                    "wear_per_minute": "0",
                    "repeat_capacity": "4",
                    "advance_bps": 0,
                    "own_limit": "0",
                    "line_limit": "0",
                    "fee_bps": 0,
                }
                repeat = {
                    "route": other,
                    "start": day.isoformat(),
                    "terms": terms,
                    "bids": [{"buyer_id": buyer, "quantity": "4", "budget": "36"}],
                    "cash": {buyer: "36"},
                }
                response = client.post(cycle_url, json=repeat)
                assert response.status_code == 200, response.text
                scenario = response.json()["data"]
                assert "no-store" in response.headers["cache-control"]
                assert scenario["best"]["buyers"] == [buyer]
                assert Decimal(scenario["best"]["avoided"]) == 24
                assert [Decimal(p["arrears"]) for p in scenario["best"]["periods"]] == [16, 8, 0]
                assert all(
                    Decimal(p["materials"][0]["closing"]) == 8 for p in scenario["best"]["periods"]
                )
                # The buyer is also the old creditor. Its receipts are spendable
                # from the following day, so three orders need only 20 at entry.
                assert Decimal(scenario["best"]["closing"][buyer]) == 24
                assert Decimal(scenario["best"]["next_buyer_gap"]) == 0
                thin = {**repeat, "cash": {buyer: "20"}}
                gap = client.post(cycle_url, json=thin).json()["data"]["best"]
                assert Decimal(gap["closing"][buyer]) == 8 and Decimal(gap["next_buyer_gap"]) == 4
                strict = {**thin, "terms": {**terms, "require_buffer": True}}
                assert client.post(cycle_url, json=strict).json()["data"]["blocked"] == {
                    "buyer_buffer": 1
                }
                extra = client.post(cycle_url, json={**strict, "cash": {buyer: "24"}}).json()[
                    "data"
                ]["best"]
                assert Decimal(extra["sales"]) == 36 and Decimal(extra["closing"][buyer]) == 12
                lender = str(members["controller"])
                chain = {
                    "wages": {buyer: "1"},
                    "sources": {
                        "A": [{"member_id": lender, "capacity": "4", "external": "0.50", "days": 1}]
                    },
                }
                local_terms = {
                    **terms,
                    "job": {**recipe, "extra": "1"},
                    "advance_bps": 4000,
                    "chain": chain,
                }
                scenario_body = {**repeat, "terms": local_terms, "shock": {"period": 2}}
                linked_result = client.post(cycle_url, json=scenario_body)
                assert linked_result.status_code == 200, linked_result.text
                linked = linked_result.json()["data"]
                local = linked["best"]["periods"][0]["local"]
                assert Decimal(local["retained"]) == 6 and Decimal(local["external"]) == 2
                assert Decimal(local["buyers"][0]["income"]) == 4
                protection = {"start_bps": 2500, "work_bps": 2500, "cover_bps": 0, "pledges": {}}
                recovery = {"accepted_bps": 0, "resume": True, "repair_days": 2, "repair_cost": "0"}
                funded_terms = {
                    **terms,
                    "job": local_terms["job"],
                    "advance_bps": 4000,
                    "line_limit": "2",
                    "stages": protection,
                }
                funded = {
                    **repeat,
                    "cash": {buyer: "36", lender: "2"},
                    "lender_id": lender,
                    "terms": funded_terms,
                    "shock": {"period": 1},
                    "recovery": recovery,
                }
                projected = client.post(cycle_url, json=funded)
                assert projected.status_code == 200, projected.text
                preview = projected.json()["data"]
                assert preview["interruption"] is None
                assert Decimal(preview["best"]["periods"][0]["funding"]["held"]) == 2
                assert Decimal(preview["restart"]["orders"][0]["unlocked"]) == 10
                assert Decimal(preview["restart"]["loan_due"]) == 2
                assert Decimal(preview["restart"]["refund_due"]) == 2
                assert preview["restart"]["periods"][-1]["reason"] == "claims"
                pooled = {
                    **protection,
                    "start_bps": 5000,
                    "work_bps": 5000,
                    "cover_bps": 5000,
                    "pledges": {lender: "2"},
                }
                shared = {
                    **funded,
                    "lender_id": None,
                    "terms": {**funded_terms, "line_limit": "0", "stages": pooled},
                }
                split = client.post(cycle_url, json=shared).json()["data"]["restart"]
                assert Decimal(split["covered"]) == 2 and Decimal(split["refund_due"]) == 2
                assert split["covered_at"] == (day + timedelta(days=27)).isoformat()
                partial = {**funded, "recovery": {**recovery, "accepted_bps": 7500}}
                settlement = client.post(cycle_url, json=partial).json()["data"]["restart"]
                assert Decimal(settlement["orders"][0]["accepted"]) == 3
                assert Decimal(settlement["sales"]) == 33 and settlement["restarted"] == 2
                assert settlement["covered_at"] is None
                for bad in [
                    {"shock": None},
                    {"recovery": {**recovery, "immediate_cover": True}},
                    {"recovery": None},
                    {"recovery": {**recovery, "accepted_bps": 10000}},
                    {"terms": {**funded_terms, "stages": pooled}},
                    {
                        "terms": {
                            **funded_terms,
                            "stages": {**pooled, "pledges": {str(uuid4()): "2"}},
                        }
                    },
                ]:
                    assert client.post(cycle_url, json={**funded, **bad}).status_code == 422
                alt = {
                    "material": "A",
                    "price": "1.50",
                    "lead_days": 3,
                    "stages": [
                        {"member_id": buyer, "capacity": "4", "days": 1, "external": "0.50"}
                    ],
                }
                support = {
                    "limit": "0",
                    "fund": {},
                    "outage_days": 84,
                    "alternatives": [alt],
                    "repeats": [{"period": 2, "material": "A", "accepted_bps": 5000}],
                }
                resupply = {
                    **scenario_body,
                    "cash": {buyer: "36", lender: "4"},
                    "shock": {"period": 1, "material": "A"},
                    "recovery": {**recovery, "continuity": support},
                }
                with patch(
                    "cooperative_clearing.modules.risk.application.cycle.preview_trade",
                    side_effect=[{}, risk_error("TRADE_MEMBER_EXCEEDED")],
                ) as preview_check:
                    rejected = client.post(cycle_url, json=resupply)
                    assert rejected.status_code == 200, rejected.text
                    assert preview_check.await_count == 2
                    assert any(
                        str(c.supplier) == buyer and c.amount == 6
                        for c in preview_check.await_args.args[-1]
                    )
                    continuation = rejected.json()["data"]["restart"]["continuity"]
                    assert continuation["windows"][0]["rejected"] == {"outage": 1, "limits": 1}
                    assert continuation["skipped"] == [2]
                unknown = {**support, "limit": "1", "fund": {str(uuid4()): "1"}}
                bad_actor = client.post(
                    cycle_url, json={**resupply, "recovery": {**recovery, "continuity": unknown}}
                )
                assert (
                    bad_actor.status_code == 422
                    and bad_actor.json()["error"]["code"] == "RISK_CONTINUITY_INVALID"
                )
                actual = client.post(cycle_url, json=resupply)
                assert actual.status_code == 200, actual.text
                assert actual.json()["data"]["restart"]["continuity"]["windows"][0]["checked"] == 2
                horizon = {
                    "limit": "0",
                    "fund": {},
                    "outage_days": 84,
                    "alternatives": [alt],
                    "months": 18,
                    "target": "0",
                    "monthly": "0",
                    "premium_bps": 5000,
                    "diversify": True,
                    "crises": [{"month": 15, "material": "A", "accepted_bps": 0}],
                }
                annual = {**repeat, "terms": local_terms, "outlook": horizon}
                with patch(
                    "cooperative_clearing.modules.risk.application.cycle.preview_trade",
                    side_effect=[{}, risk_error("TRADE_MEMBER_EXCEEDED")],
                ) as preview_check:
                    long_result = client.post(cycle_url, json=annual)
                    assert long_result.status_code == 200, long_result.text
                    assert preview_check.await_count == 2
                    data = long_result.json()["data"]
                    assert data["best"] == linked["best"]
                    outlook = data["outlook"]
                    assert len(outlook["periods"]) == 18 and outlook["skipped"] == [15]
                    assert outlook["periods"][1]["rejected"]["limits"] == 1
                    assert outlook["running"] == 3 and outlook["periods"][3]["reason"] == "budget"
                    assert Decimal(outlook["sales"]) == 36
                for invalid in [
                    {"crises": [{"month": 19, "material": "A", "accepted_bps": 0}]},
                    {"limit": "1", "fund": {str(uuid4()): "1"}, "monthly": "1", "target": "1"},
                    {"months": 25},
                ]:
                    assert (
                        client.post(
                            cycle_url, json={**annual, "outlook": {**horizon, **invalid}}
                        ).status_code
                        == 422
                    )
                failure = linked["interruption"]
                assert Decimal(failure["prepaid"]) == 4 and Decimal(failure["released"]) == 8
                assert Decimal(failure["refund_due"]) == 4 and Decimal(failure["sales"]) == 12
                assert Decimal(failure["stock"]["A"]) == 4
                with patch(
                    "cooperative_clearing.modules.risk.application.cycle.preview_trade",
                    return_value={},
                ) as check:
                    lost = client.post(
                        cycle_url, json={**scenario_body, "shock": {"period": 1, "material": "A"}}
                    ).json()["data"]["interruption"]
                    assert Decimal(lost["prepaid"]) == 4 and Decimal(lost["refund_due"]) == 2
                    claims = check.await_args.args[-1]
                    assert sorted(c.amount for c in claims) == [4, 4, 12]
                    assert any(
                        str(c.supplier) == lender and c.buyer == members["custodian_a"]
                        for c in claims
                    )
                for changes in [
                    {"shock": {"period": 4}},
                    {"shock": {"period": 1, "material": "missing"}},
                    {"terms": {**local_terms, "chain": {"wages": {str(uuid4()): "1"}}}},
                    {
                        "terms": {
                            **local_terms,
                            "chain": {
                                "sources": {
                                    "A": [{**chain["sources"]["A"][0], "member_id": str(uuid4())}]
                                }
                            },
                        }
                    },
                ]:
                    assert (
                        client.post(cycle_url, json={**scenario_body, **changes}).status_code == 422
                    )
                financed = {
                    **repeat,
                    "cash": {buyer: "36", lender: "2"},
                    "lender_id": lender,
                    "terms": {
                        **terms,
                        "line_limit": "2",
                        "fee_bps": 500,
                        "job": {**recipe, "fixed": "2"},
                    },
                }
                with patch(
                    "cooperative_clearing.modules.risk.application.cycle.preview_trade",
                    return_value={},
                ) as preview:
                    loan = client.post(cycle_url, json=financed).json()["data"]["best"]
                    assert Decimal(loan["peak_draw"]) == 2
                    assert Decimal(loan["financing_fees"]) == Decimal("0.30")
                    sale, repayment = preview.await_args.args[-1]
                    assert sale.amount == 12 and repayment.amount == Decimal("2.10")
                    assert repayment.buyer == members["custodian_a"]
                    assert str(repayment.supplier) == lender and not repayment.partial_allowed
                with patch(
                    "cooperative_clearing.modules.risk.application.cycle.preview_trade",
                    side_effect=risk_error("TRADE_RECEIVABLES_EXCEEDED", 409),
                ):
                    veto = client.post(cycle_url, json=repeat).json()["data"]
                    assert veto["best"] is None and veto["failed_limits"] == 1
                for patch_body, code in [
                    ({"route": str(uuid4())}, 409),
                    ({"bids": repeat["bids"] * 2}, 422),
                    ({"cash": {str(uuid4()): "100"}}, 422),
                    ({"terms": {**terms, "materials": [{**stock, "lot_id": str(uuid4())}]}}, 409),
                    ({"start": (day - timedelta(days=1)).isoformat()}, 409),
                ]:
                    assert client.post(cycle_url, json={**repeat, **patch_body}).status_code == code
                user = people["custodian_a"]
                assert client.post(cycle_url, json=repeat).status_code == 403
                user = replace(
                    people["risk"], roles=(RoleGrant(uuid4(), RoleCode.RISK_ADMIN, uuid4()),)
                )
                assert client.post(cycle_url, json=repeat).status_code == 404
                user = people["risk"]
                repeated = {**item, "spare": "8"}
                pair = client.post(
                    url, json={**payload, "cash": {buyer: "24"}, "orders": [repeated, repeated]}
                )
                assert pair.status_code == 200, pair.text
                batch = pair.json()["data"]
                assert batch["checked"] == 4 and batch["over_capacity"] == 1
                assert batch["best"]["chosen"] == ["1"]
                assert Decimal(batch["best"]["repaid"]) == 12
                # Both choices fit individually. A veto on the first ranked
                # basket must lead to another full credit check for the next.
                with patch(
                    "cooperative_clearing.modules.risk.application.demand.preview_trade",
                    side_effect=[{}, risk_error("TRADE_RECEIVABLES_EXCEEDED", 409), {}],
                ) as limits:
                    retry = client.post(
                        url, json={**payload, "cash": {buyer: "24"}, "orders": [repeated, repeated]}
                    )
                    assert retry.status_code == 200, retry.text
                    assert retry.json()["data"]["failed_limits"] == 1
                    assert retry.json()["data"]["best"]["chosen"] == ["2"]
                    assert limits.await_count == 3
                # One physically impossible switch must not block a smaller order.
                mixed = client.post(
                    url,
                    json={
                        **payload,
                        "cash": {buyer: "30"},
                        "orders": [{**repeated, "quantity": "7"}, {**repeated, "quantity": "3"}],
                    },
                )
                assert mixed.status_code == 200, mixed.text
                assert mixed.json()["data"]["over_capacity"] == 2
                assert mixed.json()["data"]["best"]["chosen"] == ["2"]
                assert Decimal(mixed.json()["data"]["best"]["repaid"]) == 9
                for change in (
                    {"cash": {}},
                    {"max_loss_bps": 9999},
                    {"orders": [{**item, "spare": "3"}]},
                ):
                    check = client.post(url, json={**payload, **change})
                    assert check.status_code == 200 and not check.json()["data"]["best"]["chosen"]
                for change in (
                    {"orders": [{**item, "alternative": mismatch}]},
                    {"orders": [item, item, item]},
                    {"orders": [{**item, "quantity": "0.1234"}]},
                    {"cash": {str(uuid4()): "3"}},
                    {"orders": [{**item, "quantity": "11"}]},
                    {"max_loss_bps": 10001},
                ):
                    assert client.post(url, json={**payload, **change}).status_code in (409, 422)
                clock.now.return_value = start + timedelta(days=6)
                assert client.post(url, json=payload).status_code == 409
            async with db.read_snapshot() as session:
                assert before == await session.scalar(select(func.count()).select_from(SignedEvent))
                unchanged = await session.get(Obligation, oid)
                assert unchanged and unchanged.version == version and unchanged.due_at == due

            # A real reservation on one listing also consumes the producer's shared
            # capacity on another listing. It must not consume the same batch twice.
            user = people["custodian_b"]
            base = "/api/v1/federation/purchase-intents"
            intent = client.post(
                base,
                headers={"Idempotency-Key": str(uuid4())},
                json={
                    "offer_record_id": offer_ids[other],
                    "quote_record_id": other,
                    "quantity": "3.000",
                    "destination_region": "EAST-DISTRICT",
                    "delivery_address_text": "Example farm 2",
                    "delivery_contact_name": "Demo",
                    "delivery_contact_phone": "+1 555 010 2000",
                    "delivery_instructions": "Call",
                    "max_landed_cost": "9.00",
                    "expires_at": (now + timedelta(minutes=30)).isoformat(),
                },
            )
            assert intent.status_code == 201, intent.text
            intent_id = intent.json()["data"]["object_id"]
            for kind in ("goods", "logistics"):
                response = client.post(
                    f"{base}/{intent_id}/reserve-{kind}",
                    headers={"Idempotency-Key": str(uuid4())},
                    json={"expires_at": (now + timedelta(minutes=20)).isoformat()},
                )
                assert response.status_code == 201, response.text
            user = people["risk"]
            routes = client.get(url).json()["data"]["routes"]
            assert {r["id"]: Decimal(r["free"]) for r in routes} == {
                first: 10,
                other: 3,
                mismatch: 3,
            }
            limited = client.post(url, json=payload)
            assert limited.status_code == 200, limited.text
            assert limited.json()["data"]["over_capacity"] == 1
            assert not limited.json()["data"]["best"]["chosen"]
