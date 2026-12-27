"""Operate the insurance pool around the real adjudication and settlement fixture."""

from collections.abc import Mapping
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from cooperative_clearing.api.dependencies import get_principal
from cooperative_clearing.main import create_app
from cooperative_clearing.modules.identity.domain.types import Principal
from cooperative_clearing.modules.inventory.application.catalog import CatalogService
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.infrastructure.database import Database
from tests.integration.test_inventory_flow import evidence


class InsuranceWorkflow:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        coop: UUID,
        people: dict[str, Principal],
        policy: UUID,
    ) -> None:
        self.settings, self.db, self.coop, self.people = settings, db, coop, people
        self.app = create_app(settings, manage_runtime=False)
        self.app.state.database = db
        self.user = "admin"
        self.app.dependency_overrides[get_principal] = lambda: self.people[self.user]
        self.path = f"/api/v1/risk/policies/{policy}/insurance"

    async def proof(self, user: str = "admin", kind: str = "RISK_RESERVE") -> str:
        return str(
            await evidence(
                self.db,
                self.settings,
                self.people[user],
                self.coop,
                str(uuid4()).encode(),
                "receipt.txt",
                kind=kind,
            )
        )

    def get(self, client: TestClient, suffix: str = "") -> dict[str, Any]:
        self.user = "risk"
        response = client.get(self.path + suffix)
        assert response.status_code == 200, response.text
        assert "no-store" in response.headers["cache-control"]
        data = response.json()["data"]
        assert isinstance(data, dict)
        return data

    def post(
        self,
        client: TestClient,
        path: str,
        data: Mapping[str, object],
        actor: str = "admin",
        expected: int = 201,
    ) -> str | None:
        self.user = actor
        headers = {"Idempotency-Key": str(uuid4())}
        result = client.post(path, json=data, headers=headers)
        assert result.status_code == expected, result.text
        if expected != 201:
            return None
        retry = client.post(path, json=data, headers=headers)
        assert retry.json()["data"]["replayed"]
        key = result.json()["data"]["object_id"]
        assert isinstance(key, str)
        return key

    async def propose(self, client: TestClient, op: str, **fields: object) -> dict[str, Any]:
        receipt = await self.proof()
        key = self.post(
            client, self.path + "/proposals", {"operation": op, "evidence_id": receipt, **fields}
        )
        entry = next(e for e in self.get(client)["entries"] if e["id"] == key)
        assert isinstance(entry, dict)
        return entry

    async def decide(
        self,
        client: TestClient,
        entry: dict[str, Any],
        approve: bool = True,
        expected: int = 201,
        actor: str = "risk",
    ) -> None:
        self.post(
            client,
            self.path + "/" + entry["id"] + "/decision",
            {
                "approve": approve,
                "proposal_hash": entry["proposal_hash"],
                "evidence_id": await self.proof(actor),
            },
            actor,
            expected,
        )

    async def start(self, unit: str) -> None:
        async with self.db.session() as session:
            await CatalogService(self.settings).create_unit(
                session,
                principal=self.people["admin"],
                cooperative_id=self.coop,
                code=unit,
                name="Indemnity unit",
                symbol="IC",
                dimension="VALUATION",
                decimal_scale=2,
                idempotency_key=str(uuid4()),
                request_id=None,
            )
            await session.commit()
        with TestClient(self.app) as client:
            self.user = "owner"
            assert client.get(self.path).status_code == 403
            assert client.post(self.path + "/stress", json={}).status_code == 403
            premiums = self.path + "/premiums/stress"
            assert client.post(premiums, json={}).status_code == 403
            joint = self.path + "/joint-stress"
            assert client.post(joint, json={}).status_code == 403
            assert self.get(client)["rules"] is None
            trial = client.post(self.path + "/stress", json={"months": 36})
            assert trial.status_code == 200 and "no-store" in trial.headers["cache-control"]
            assert len(trial.json()["data"]["timeline"]) == 36
            trial = client.post(premiums, json={"months": 12, "surge": 30})
            assert trial.status_code == 200 and "no-store" in trial.headers["cache-control"]
            report = trial.json()["data"]
            assert len(report["trials"]) == 4
            assert len(report["trials"][-1]["timeline"]) == 12
            assert report["trials"][-1]["direct"] == 0
            assert client.post(premiums, json={"cap_bps": 10001}).status_code == 422
            result = client.post(joint, json={"months": 12, "demand_cut_bps": 8000})
            assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
            assert len(result.json()["data"]["trials"][-1]["timeline"]) == 12
            assert client.post(joint, json={"months": 121}).status_code == 422
            assert not self.get(client)["entries"]
            entry = await self.propose(
                client,
                "RULES",
                rules={
                    "target": "100",
                    "floor": "10",
                    "deductible": "1",
                    "share_bps": 8000,
                    "claim_limit": "30",
                    "group_limit": "40",
                },
            )
            await self.decide(client, entry, actor="admin", expected=403)
            await self.decide(client, entry)
            payer = str(self.people["custodian_b"].member_id)
            funding = await self.propose(
                client, "FUND", member_id=payer, amount="11", reference="premium-1"
            )
            assert Decimal(self.get(client)["balance"]) == 0
            await self.decide(client, funding)
            assert Decimal(self.get(client)["balance"]) == 11
            self.post(
                client,
                self.path + "/proposals",
                {
                    "operation": "FUND",
                    "amount": "5",
                    "reference": " PREMIUM-1 ",
                    "evidence_id": await self.proof(),
                    "member_id": payer,
                },
                expected=409,
            )
            self.user = "risk"
            other = client.get(self.path.replace("/insurance", "/reserve"))
            assert other.status_code == 200, other.text
            assert not other.json()["data"]["entries"]

    def waiting(self) -> None:
        with TestClient(self.app) as client:
            report = self.get(client)
            assert report["snapshot_hash"] is None
            assert report["depleted"] == {}
            assert not report["claims"]

    async def finish(self, account: UUID, recipient: UUID, version: int) -> None:
        with TestClient(self.app) as client:
            report = self.get(client)
            assert Decimal(report["depleted"][str(account)]) == 11
            claim = report["claims"][0]
            assert Decimal(claim["residual"]) == 4
            assert Decimal(claim["amount"]) == 1
            entry = await self.propose(client, "ALLOCATE", snapshot_hash=report["snapshot_hash"])
            stale = await self.propose(client, "ALLOCATE", snapshot_hash=report["snapshot_hash"])
            await self.decide(client, entry)
            await self.decide(client, stale, expected=409)
            await self.decide(client, stale, approve=False)
            report = self.get(client)
            assert Decimal(report["held"]) == 1 and Decimal(report["available"]) == 0
            plan = report["funding"]
            assert Decimal(plan["outstanding"]) == Decimal("1.4")
            assert Decimal(plan["required"]) == Decimal("12.4") + Decimal(plan["shock"])
            assert Decimal(plan["proposed"]) == 0
            assert {m["blocked"] for m in plan["members"]} == {"NO_PLAN"}
            assert Decimal(report["claims"][0]["paid"]) == 0
            release = await self.propose(
                client, "RELEASE", member_id=str(recipient), allocation_id=entry["id"]
            )
            await self.decide(client, release)
            report = self.get(client)
            assert Decimal(report["available"]) == 1
            entry = await self.propose(client, "ALLOCATE", snapshot_hash=report["snapshot_hash"])
            await self.decide(client, entry)
            pay = await self.propose(
                client,
                "PAY",
                member_id=str(recipient),
                allocation_id=entry["id"],
                reference="payment-1",
            )
            await self.decide(client, pay)
            report = self.get(client)
            assert Decimal(report["balance"]) == 10 and Decimal(report["held"]) == 0
            assert Decimal(report["claims"][0]["paid"]) == 1
            topup = await self.propose(
                client, "FUND", member_id=str(recipient), amount="10", reference="premium-2"
            )
            await self.decide(client, topup)
            # The deductible, share and first payment must not be charged a second time.
            report = self.get(client)
            assert Decimal(report["claims"][0]["amount"]) == Decimal("1.4")
            followup = await self.propose(client, "ALLOCATE", snapshot_hash=report["snapshot_hash"])
            await self.decide(client, followup)
            rollover = await self.propose(
                client,
                "PAY",
                member_id=str(recipient),
                allocation_id=followup["id"],
                reference="payment-2",
            )
            await self.decide(client, rollover)
            report = self.get(client)
            assert Decimal(report["claims"][0]["paid"]) == Decimal("2.4")
            assert Decimal(report["claims"][0]["amount"]) == 0
            assert report["snapshot_hash"] is None
            contribution = f"/api/v1/risk/accounts/{account}/contributions"
            body = {
                "restore_only": True,
                "expected_version": version,
                "source_reference": "restore-1",
                "evidence_ids": [await self.proof(kind="RISK_SHARE_CONTRIBUTION")],
            }
            self.post(
                client,
                contribution,
                {**body, "amount": "4", "evidence_ids": [await self.proof()]},
                expected=403,
            )
            self.post(
                client,
                contribution,
                {
                    **body,
                    "amount": "4",
                    "evidence_ids": [await self.proof("risk", "RISK_SHARE_CONTRIBUTION")],
                },
                expected=403,
            )
            self.post(client, contribution, {**body, "amount": "12"}, expected=409)
            self.post(
                client,
                contribution,
                {**body, "amount": "6", "source_reference": "Premium-2"},
                expected=409,
            )
            self.post(client, contribution, {**body, "amount": "6"})
            self.post(
                client,
                contribution,
                {
                    **body,
                    "amount": "1",
                    "expected_version": version + 1,
                    "source_reference": "new-ref",
                },
                expected=409,
            )
            report = self.get(client)
            assert Decimal(report["depleted"][str(account)]) == 5
            assert Decimal(report["balance"]) == Decimal("18.6")
            assert Decimal(report["paid"]) == Decimal("2.4")
            self.post(
                client,
                self.path + "/proposals",
                {
                    "operation": "FUND",
                    "evidence_id": await self.proof(),
                    "reference": "RESTORE-1",
                    "member_id": str(recipient),
                    "amount": "1",
                },
                expected=409,
            )
