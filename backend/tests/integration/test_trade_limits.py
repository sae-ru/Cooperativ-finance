import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from cooperative_clearing.cli import initialize_node
from cooperative_clearing.modules.clearing.application.service import ClearingService
from cooperative_clearing.modules.clearing.infrastructure.models import (
    ClearingCycle,
    ClearingPolicy,
)
from cooperative_clearing.modules.exchange.application.service import (
    ExchangeService,
    ObligationDraft,
)
from cooperative_clearing.modules.exchange.infrastructure.models import Deal, Obligation
from cooperative_clearing.modules.identity.domain.types import RoleCode
from cooperative_clearing.modules.inventory.application.catalog import CatalogService
from cooperative_clearing.modules.risk.application.liquidity import LiquidityDraft
from cooperative_clearing.modules.risk.application.service import RiskService
from cooperative_clearing.modules.risk.application.trade import review_liquidity, trade_positions
from cooperative_clearing.modules.risk.infrastructure.models import RiskPolicy
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.domain.errors import DomainError
from cooperative_clearing.shared.infrastructure.database import Database
from tests.integration.test_inventory_flow import create_actors, evidence
from tests.integration.test_risk_flow import grant_role


@pytest.mark.integration
@pytest.mark.parametrize("dynamic", [False, True])
async def test_last_consents_share_one_line_but_do_not_block_repayment(
    tmp_path: Path, dynamic: bool
) -> None:
    settings = Settings(service_name="trade-limits", blob_root=tmp_path)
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
            proposed = await risk.propose_policy(
                session,
                principal=people["admin"],
                cooperative_id=coop,
                denomination="TEST_CREDIT",
                liquidity=LiquidityDraft(
                    14,
                    5000,
                    start + timedelta(days=6),
                    {
                        members["admin"]: Decimal(100),
                        members["custodian_a"]: Decimal(100),
                        members["controller"]: Decimal(50),
                    },
                )
                if dynamic
                else None,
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
                evidence_ids=[proof],
                idempotency_key=str(uuid4()),
                request_id=None,
            )
            policy = await session.get(RiskPolicy, proposed.object_id)
            assert policy and policy.terms_payload["trade_limits"]
            policy_hash = policy.terms_hash
            await session.commit()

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
                            due_at=start + timedelta(days=2 if buyer == "custodian_a" else 1),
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

        a = await prepare("admin", "custodian_a", "60")
        b = await prepare("admin", "custodian_a", "60")
        assert await confirm(a) == "RISK_TRADE_LIMITS_REQUIRED"
        async with db.session() as session:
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
            link = await risk.propose_related_link(
                session,
                principal=people["risk"],
                cooperative_id=coop,
                member_a_id=members["admin"],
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
        assert sorted(await asyncio.gather(confirm(a), confirm(b))) == [
            "OK",
            "RISK_TRADE_DEBT_EXCEEDED",
        ]
        if dynamic:
            assert (
                await confirm(await prepare("custodian_b", "controller", "1"))
                == "RISK_TRADE_LIQUIDITY_EXCEEDED"
            )
        assert (
            await confirm(await prepare("custodian_b", "controller", "51"))
            == "RISK_TRADE_RELATED_DEBT_EXCEEDED"
        )
        assert (
            await confirm(await prepare("controller", "custodian_a", "36"))
            == "RISK_TRADE_RECEIVABLES_EXCEEDED"
        )
        assert await confirm(await prepare("admin", "controller", "40")) == "OK"
        assert await confirm(await prepare("custodian_a", "admin", "30")) == "OK"
        assert (
            await confirm(await prepare("admin", "controller", "0.01"))
            == "RISK_TRADE_DEBT_EXCEEDED"
        )
        async with db.session() as session:
            rows = list(
                await session.scalars(
                    select(Obligation).where(Obligation.unit_id == unit.object_id)
                )
            )
            assert len(rows) == 3
            if dynamic:
                active = await session.get(RiskPolicy, proposed.object_id)
                assert active is not None
                report = await review_liquidity(session, active)
                assert len(report.members) == len(members)
                first = report.members[0]
                assert first.member_id == str(members["admin"]) and first.impact == 30
                assert first.ceiling == 85 and first.excess == 15 and first.gross == 100
                (own,) = await trade_positions(session, [coop], members["admin"])
                assert Decimal(own["debt_limit"]) == 85 and Decimal(own["debt_available"]) == 0
            else:
                static = await session.get(RiskPolicy, proposed.object_id)
                assert static is not None
                trial = await review_liquidity(session, static, (14, 5000, Decimal(70)))
                assert trial.valid_until is None and trial.members[0].ceiling == 55
                (own,) = await trade_positions(session, [coop], members["admin"])
                assert Decimal(own["debt_limit"]) == 100
            inputs = await ClearingService._input_entries(
                session,
                ClearingCycle(cooperative_id=coop, period_end=datetime(2035, 1, 2, tzinfo=UTC)),
                ClearingPolicy(valuation_unit_id=unit.object_id, decimal_scale=2),
                rows,
            )
            assert all(item.eligible for item in inputs)
        if dynamic:
            # Both deals fit the statutory 100 and group 110, but together
            # exceed this buyer's approved revolving coverage budget of 50.
            left = await prepare("controller", "custodian_b", "30")
            right = await prepare("controller", "custodian_b", "30")
            assert sorted(await asyncio.gather(confirm(left), confirm(right))) == [
                "OK",
                "RISK_TRADE_LIQUIDITY_EXCEEDED",
            ]
    finally:
        await db.dispose()
