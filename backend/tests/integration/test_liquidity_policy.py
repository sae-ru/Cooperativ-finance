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
from cooperative_clearing.modules.risk.application.service import RiskService
from cooperative_clearing.modules.risk.application.trade import (
    Charge,
    check_trade,
    review_liquidity,
)
from cooperative_clearing.modules.risk.domain.types import ShareContour
from cooperative_clearing.modules.risk.infrastructure.models import RiskPolicy
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.domain.errors import DomainError
from cooperative_clearing.shared.infrastructure.database import Database
from tests.integration.insurance_workflow import InsuranceWorkflow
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
        insurance = InsuranceWorkflow(settings, db, coop, people, UUID(pid))
        with TestClient(insurance.app) as client:
            rules = await insurance.propose(
                client,
                "RULES",
                rules=dict(
                    target="100",
                    floor="10",
                    deductible="1",
                    share_bps=8000,
                    claim_limit="30",
                    group_limit="80",
                ),
            )
            await insurance.decide(client, rules)
            plan = insurance.get(client)["funding"]
            assert Decimal(plan["proposed"]) == Decimal("15.06")
            url = insurance.path + "/forecast"
            day = plan["forecast"]["through"]
            order = {"member_id": str(buyer), "day": day, "amount": "20"}
            preview = client.post(url, json={"orders": [order]})
            assert preview.status_code == 200 and "no-store" in preview.headers["cache-control"]
            data = preview.json()["data"]
            assert Decimal(data["proposed"]) == Decimal("8.81")
            projection = next(
                m for m in data["forecast"]["members"] if m["member_id"] == str(buyer)
            )
            assert Decimal(projection["before"]) == Decimal("15.06")
            assert Decimal(projection["cash"]["reserve"]) == 5
            assert Decimal(projection["after"]) == Decimal("26.44")
            assert Decimal(insurance.get(client)["funding"]["proposed"]) == Decimal("15.06")
            coordination = insurance.path + "/coordination"
            request = {
                "stock": 5,
                "supply": 1,
                "price": "10.00",
                "wage": "2",
                "raw": "4",
                "orders": [
                    {
                        "producer_id": str(members["admin"]),
                        "buyer_id": str(buyer),
                        "lots": 3,
                        "owned": 1,
                    }
                ],
            }
            result = client.post(coordination, json=request)
            assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
            proposal = result.json()["data"]
            # No producer budget. No expenses, no credit against a promised sale.
            assert proposal["produced"] == proposal["bought"] == 0
            assert proposal["orders"][0]["finance_gap"] == 3
            assert Decimal(proposal["urgent"]) == Decimal(proposal["proposed"]) == 10
            assert Decimal(proposal["deferred"]) == Decimal("5.06")
            assert Decimal(insurance.get(client)["funding"]["proposed"]) == Decimal("15.06")
            for invalid in (
                {"raw": "4.005"},
                {"stock": -1},
                {"storage": 0},
                {"discount_bps": 10001},
            ):
                assert client.post(coordination, json={**request, **invalid}).status_code == 422
            coordinated = client.post(
                insurance.path + "/joint-stress",
                json={"months": 12, "coordination": {"storage": 4}},
            )
            assert coordinated.status_code == 200
            scenario = coordinated.json()["data"]["trials"][-1]
            assert scenario["mode"] == "COORDINATED"
            assert all(m["coordination"]["owned"] <= 4 for m in scenario["timeline"])
            route = insurance.path + "/redistribution"
            preview = {
                **request,
                "storage_cost": "1",
                "freight": "1",
                "transfer_price": "2",
                "sources": [],
                "links": [],
            }
            proposal_response = client.post(route, json=preview)
            assert (
                proposal_response.status_code == 200
                and "no-store" in proposal_response.headers["cache-control"]
            )
            allocated = proposal_response.json()["data"]
            assert allocated["baseline"] == proposal
            assert allocated["filled"] == 0 and Decimal(allocated["unpaid"]) == 1
            assert client.post(route, json={**preview, "freight": "0.001"}).status_code == 422
            series = client.post(
                insurance.path + "/joint-stress", json={"months": 12, "routing": {}}
            )
            assert series.status_code == 200
            assert series.json()["data"]["trials"][-1]["mode"] == "SAFE"
            assert "sharing" not in allocated
            shared = client.post(route, json={**preview, "sharing": {}})
            assert shared.status_code == 200 and "no-store" in shared.headers["cache-control"]
            summary = shared.json()["data"]["sharing"]
            assert Decimal(summary["balance"]) == Decimal(summary["contributed"]) == 0
            assert (
                client.post(route, json={**preview, "sharing": {"pool_bps": -5}}).status_code == 422
            )
            benefit = client.post(
                insurance.path + "/joint-stress", json={"months": 12, "routing": {"sharing": {}}}
            )
            assert (
                benefit.status_code == 200
                and benefit.json()["data"]["trials"][-1]["mode"] == "SHARED"
            )
            assert Decimal(insurance.get(client)["funding"]["proposed"]) == Decimal("15.06")
            adaptive = client.post(route, json={**preview, "sharing": {"adaptive": {}}})
            assert adaptive.status_code == 200 and "no-store" in adaptive.headers["cache-control"]
            assert Decimal(adaptive.json()["data"]["dynamic"]["insurance"]) == 0
            assert (
                client.post(
                    route, json={**preview, "sharing": {"adaptive": {"window": 0}}}
                ).status_code
                == 422
            )
            series = client.post(
                insurance.path + "/joint-stress",
                json={"months": 12, "routing": {"sharing": {"adaptive": {}}}},
            )
            assert (
                series.status_code == 200
                and series.json()["data"]["trials"][-1]["mode"] == "BALANCED"
            )
            assert "demand" not in series.json()["data"]["trials"][-1]
            queued = client.post(
                insurance.path + "/joint-stress",
                json={"months": 12, "demand": {"buyer_waits": [0, 1, 2] * 4, "quiet_every": 4}},
            )
            assert queued.status_code == 200 and "no-store" in queued.headers["cache-control"]
            recovery = queued.json()["data"]["trials"][-1]
            assert recovery["mode"] == "RECOVERY"
            assert recovery["demand"]["totals"]["arrivals"] == 360
            assert len(recovery["demand"]["buyers"]) == 12
            assert Decimal(recovery["timeline"][0]["demand"]["cost"]) == 0
            protected = client.post(
                insurance.path + "/joint-stress",
                json={
                    "months": 12,
                    "demand": {"quiet_every": 4, "priority": {"first_months": [1] * 9 + [3, 5, 9]}},
                },
            )
            assert protected.status_code == 200 and "no-store" in protected.headers["cache-control"]
            guarded = protected.json()["data"]["trials"][-1]
            assert guarded["mode"] == "GUARDED"
            assert guarded["demand"]["priority"]["totals"]["first"] == 36
            assert len(guarded["demand"]["priority"]["buyers"]) == 12
            planned = client.post(
                insurance.path + "/joint-stress",
                json={"months": 12, "demand": {"quiet_every": 4, "priority": {"forecast": {}}}},
            )
            assert planned.status_code == 200 and "no-store" in planned.headers["cache-control"]
            last = planned.json()["data"]["trials"][-1]
            assert last["mode"] == "RESERVED" and len(last["forecast"]["buyers"]) == 12
            assert len(last["timeline"][0]["forecast"]["outlook"]) == 3
            revised = client.post(
                insurance.path + "/joint-stress",
                json={
                    "months": 12,
                    "demand": {
                        "shocks": [{"start": 5, "months": 4, "lots": 0}],
                        "priority": {"forecast": {"revision": {}}},
                    },
                },
            )
            assert revised.status_code == 200 and "no-store" in revised.headers["cache-control"]
            stress = revised.json()["data"]["forecast_stress"]
            assert stress["issued"]["error"] < stress["static"]["error"]
            assert stress["exact"]["error"] == 0
            assert stress["issued"]["costs"]["total"] == "6.3600"
            automatic = client.post(
                insurance.path + "/joint-stress",
                json={
                    "months": 12,
                    "demand": {
                        "shocks": [{"start": 5, "months": 4, "lots": 0}],
                        "priority": {"forecast": {"revision": {"selection": {}}}},
                    },
                },
            )
            assert automatic.status_code == 200
            assert "no-store" in automatic.headers["cache-control"]
            report = automatic.json()["data"]["forecast_stress"]["selection"]
            assert report["manual"] == stress["issued"]
            assert len(report["timeline"]) == 12 and report["evaluated"] == 144
            assert report["timeline"][0]["method"] == "WINDOW"
            assert report["timeline"][0]["lines"][0]["reserved"] == 3
            assert report["next_month"]["months"] == 8
            assert len(report["methods"]) == 3
            assert "stability" not in report
            options = {
                "booking_bps": 10000,
                "selection": {"service_bps": 0, "stability": {"rush_limit": 0}},
            }
            constrained = client.post(
                insurance.path + "/joint-stress",
                json={"months": 12, "demand": {"priority": {"forecast": {"revision": options}}}},
            )
            assert constrained.status_code == 200
            assert "no-store" in constrained.headers["cache-control"]
            data = constrained.json()["data"]
            stress = data["forecast_stress"]
            assert stress["issued"]["physical"]["denied"] > 0
            assert stress["issued"]["physical"]["granted"] == 0
            assert "unguarded" in stress["selection"]["stability"]
            first = stress["selection"]["timeline"][0]
            assert first["review"]["reason"] == "HISTORY"
            assert first["lines"][0]["estimate"]["slots"] == 0
            assert len(data["trials"][-1]["timeline"][0]["forecast"]["lines"]) == 12
            assert "contingency" not in stress
            contingency = {
                "incidents": [{"start": 1, "months": 1}],
                "warnings": [{"start": 1, "months": 1, "lines": 4}],
                "rush_budget": 0,
            }
            policy = {"selection": {"stability": {"contingency": contingency}}}
            body = {"months": 12, "demand": {"priority": {"forecast": {"revision": policy}}}}
            outage = client.post(insurance.path + "/joint-stress", json=body)
            assert outage.status_code == 200 and "no-store" in outage.headers["cache-control"]
            data = outage.json()["data"]
            assert all(t["timeline"][0]["produced"] == 0 for t in data["trials"])
            first_month = data["trials"][-1]["timeline"][0]
            assert first_month["incident"]["totals"]["broken"] == 36
            assert first_month["capacity_gap"] == 36
            stress = data["forecast_stress"]
            assert stress["issued"] == stress["contingency"]["zero_budget"]
            assert stress["contingency"]["intact"]["emergency"]["broken"] == 0
            assert "economics" not in first_month["incident"]
            assert "blind" not in stress["contingency"]
            terms = {
                "buyer_bps": 4000,
                "groups": [{"lines": [2, 5, 10], "risk_bps": 10000}],
                "incidents": [{"group": 1, "start": 3, "months": 1}],
            }
            contingency["economics"] = terms
            run = client.post(insurance.path + "/joint-stress", json=body)
            assert run.status_code == 200 and "no-store" in run.headers["cache-control"]
            report = run.json()["data"]
            third = report["trials"][-1]["timeline"][2]["incident"]
            assert third["totals"]["installed"] == 27
            assert third["economics"]["incidents"] == [1]
            stress = report["forecast_stress"]
            assert Decimal(stress["issued"]["economics"]["totals"]["buyer"]["fee"]) > 0
            assert "blind" in stress["contingency"]
            assert "uncalibrated" not in stress["contingency"]
            consent = dict(role="maker", line=2, monthly=1, limit=2, through=3)
            terms["funding"] = {"pledges": [consent]}
            funded = client.post(insurance.path + "/joint-stress", json=body)
            assert funded.status_code == 200 and "no-store" in funded.headers["cache-control"]
            data = funded.json()["data"]
            audit = data["forecast_stress"]["issued"]["economics"]
            assert "self_funded" in data["forecast_stress"]["contingency"]
            assert "funding" in audit
            for payer in ("maker", "buyer"):
                assert not Decimal(audit["totals"][payer]["due"])
            first = data["trials"][-1]["timeline"][0]["incident"]["economics"]["funding"]
            assert Decimal(first["calibration"]["factor"]) == Decimal("0.25")
            assert "pool" not in first
            deposit = dict(role="maker", line=1, monthly=1, limit=4)
            terms["funding"] = dict(
                pledges=[consent],
                pool=dict(contributors=[deposit], holds=[dict(start=4, months=2)]),
            )
            pooled = client.post(insurance.path + "/joint-stress", json=body)
            assert pooled.status_code == 200
            comparison = pooled.json()["data"]["forecast_stress"]["pool"]
            assert comparison["no_pool"]["economics"]["funding"]["pool"]["deposited"] == 0
            deposit["line"] = 2
            assert client.post(insurance.path + "/joint-stress", json=body).status_code == 422
            terms["funding"] = dict(pledges=[consent])
            consent["through"] = 13
            assert client.post(insurance.path + "/joint-stress", json=body).status_code == 422
            del terms["funding"]
            terms["groups"] = [{"lines": [1, 1]}]
            assert client.post(insurance.path + "/joint-stress", json=body).status_code == 422
            del contingency["economics"]
            contingency["incidents"] = [{"start": 12, "months": 2}]
            assert client.post(insurance.path + "/joint-stress", json=body).status_code == 422
            invalid = {"selection": {"min_history": 6, "lookback": 5}}
            assert (
                client.post(
                    insurance.path + "/joint-stress",
                    json={"demand": {"priority": {"forecast": {"revision": invalid}}}},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    insurance.path + "/joint-stress",
                    json={
                        "months": 12,
                        "demand": {"shocks": [{"start": 12, "months": 2, "lots": 0}]},
                    },
                ).status_code
                == 422
            )
            assert (
                client.post(
                    insurance.path + "/joint-stress",
                    json={"demand": {"priority": {"forecast": {"window": 0}}}},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    insurance.path + "/joint-stress",
                    json={"demand": {"priority": {"urgent_by_buyer": [1, 2]}}},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    insurance.path + "/joint-stress", json={"demand": {"buyer_waits": [1, 2]}}
                ).status_code
                == 422
            )
            assert Decimal(insurance.get(client)["funding"]["proposed"]) == Decimal("15.06")
            for bad in ({"amount": "0.005"}, {"member_id": str(uuid4())}, {"day": "2000-01-01"}):
                assert client.post(url, json={"orders": [{**order, **bad}]}).status_code == 422
            insurance.user = "controller"
            assert client.post(coordination, json=request).status_code == 403
            assert client.post(route, json=preview).status_code == 403
            assert client.post(url, json={"orders": [order]}).status_code == 403
            assert all(
                Decimal(m["amount"]) == 0 and m["blocked"] == "UNASSIGNED"
                for m in plan["members"]
                if m["member_id"] != str(buyer)
            )
            receipt = await insurance.propose(
                client, "FUND", member_id=str(buyer), amount="5", reference="dyn-1"
            )
            plan = insurance.get(client)["funding"]
            assert Decimal(plan["pending"]) == 5
            assert Decimal(plan["shortfall"]) == Decimal(plan["required"])
            assert Decimal(plan["proposed"]) == Decimal("10.06")
            await insurance.decide(client, receipt)
            plan = insurance.get(client)["funding"]
            assert Decimal(plan["pending"]) == 0
            assert Decimal(plan["shortfall"]) == Decimal(plan["required"]) - 5
            assert Decimal(plan["proposed"]) == Decimal("10.06")
            amended = await insurance.propose(
                client,
                "RULES",
                rules={**rules["terms"]["insurance_rules"], "cap_bps": 1000, "reserve_bps": 0},
            )
            assert Decimal(insurance.get(client)["funding"]["proposed"]) == Decimal("10.06")
            await insurance.decide(client, amended)
            plan = insurance.get(client)["funding"]
            assert plan["cap_bps"] == 1000
            assert plan["forecast"]["reserve_bps"] == 0
            # Replacing insurance terms cannot reset consumption of a signed budget.
            assert Decimal(plan["proposed"]) == Decimal("1.02")
            deposit = await insurance.proof(kind="RISK_SHARE_CONTRIBUTION")
            async with db.session() as session:
                await RiskService(settings).open_account(
                    session,
                    principal=people["admin"],
                    policy_id=UUID(pid),
                    member_id=buyer,
                    contour=ShareContour.GUARANTEE,
                    opening_balance=Decimal(10),
                    protected_amount=Decimal(0),
                    source_reference="guarantee deposit",
                    evidence_ids=[UUID(deposit)],
                    idempotency_key=str(uuid4()),
                    request_id=None,
                )
                await session.commit()
            # The same 10 units cannot simultaneously fund the premium.
            assert Decimal(insurance.get(client)["funding"]["proposed"]) == Decimal("0.02")
            with patch(
                "cooperative_clearing.modules.risk.application.liquidity.datetime", wraps=datetime
            ) as clock:
                clock.now.return_value = datetime.now(UTC) + timedelta(days=4)
                plan = insurance.get(client)["funding"]
                assert Decimal(plan["proposed"]) == 0
                assert {m["blocked"] for m in plan["members"]} == {"EXPIRED"}
    finally:
        await db.dispose()
