"""Operational commands used by Compose jobs and local runbooks."""

import argparse
import asyncio
import json
import logging
import signal
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from cooperative_clearing.modules.clearing.application.audit import audit_local_clearing
from cooperative_clearing.modules.clearing.application.demo import seed_demo_clearing
from cooperative_clearing.modules.crisis.application.demo import seed_demo_crisis
from cooperative_clearing.modules.exchange.application.demo import seed_demo_exchange
from cooperative_clearing.modules.federation.application.clearing_coordinator import (
    recover_pending_federated_cycles,
)
from cooperative_clearing.modules.federation.application.clearing_demo import (
    seed_demo_inter_node_clearing,
)
from cooperative_clearing.modules.federation.application.demo import seed_demo_federation
from cooperative_clearing.modules.federation.application.discovery_demo import (
    seed_demo_discovery,
)
from cooperative_clearing.modules.federation.application.inter_node_clearing import (
    expire_stale_federated_prepares,
)
from cooperative_clearing.modules.federation.application.peer_reservations import (
    expire_stale_reservations,
)
from cooperative_clearing.modules.identity.application.bootstrap import (
    bootstrap_identity as bootstrap_identity_store,
)
from cooperative_clearing.modules.identity.application.bootstrap import (
    seed_demo_identity,
)
from cooperative_clearing.modules.identity.application.service_clients import (
    cleanup_service_client_runtime_state,
)
from cooperative_clearing.modules.inventory.application.custody_continuity_demo import (
    seed_demo_custody_continuity,
)
from cooperative_clearing.modules.inventory.application.demo import (
    seed_demo_catalog,
    seed_demo_inventory,
)
from cooperative_clearing.modules.journal.application.outbox import dispatch_outbox_batch
from cooperative_clearing.modules.journal.application.service import (
    IntegrityReport,
    initialize_node_key,
    verify_journal,
)
from cooperative_clearing.modules.node.infrastructure.repository import NodeRepository
from cooperative_clearing.modules.operations.application.restore_consistency import (
    restore_consistency_payload,
    verify_restore_consistency,
)
from cooperative_clearing.modules.operations.application.status import (
    GetOperationalSnapshot,
    snapshot_payload,
)
from cooperative_clearing.modules.responsibility.application.demo import (
    seed_demo_responsibility,
)
from cooperative_clearing.modules.rights.application.demo import seed_demo_rights
from cooperative_clearing.modules.risk.application.antifraud_demo import seed_demo_antifraud
from cooperative_clearing.modules.risk.application.compensation_demo import (
    seed_demo_compensation,
)
from cooperative_clearing.modules.risk.application.demo import seed_demo_risk
from cooperative_clearing.modules.solidarity.application.demo import seed_demo_solidarity
from cooperative_clearing.modules.trust.application.demo import seed_demo_trust
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.core.logging import configure_logging, event_fields
from cooperative_clearing.shared.infrastructure.database import Database

logger = logging.getLogger(__name__)


async def initialize_node(settings: Settings) -> None:
    database = Database.from_settings(settings)
    try:
        async with database.session() as session:
            await NodeRepository(session).initialize_profile(settings)
            await initialize_node_key(session, settings)
            await session.commit()
    finally:
        await database.dispose()


async def initialize_identity(settings: Settings) -> None:
    database = Database.from_settings(settings)
    try:
        async with database.session() as session:
            await bootstrap_identity_store(session, settings)
            await session.commit()
    finally:
        await database.dispose()


async def seed_demo(settings: Settings) -> None:
    if not settings.demo_data_enabled:
        raise RuntimeError("demo data is not enabled for this environment")
    database = Database.from_settings(settings)
    try:
        async with database.session() as session:
            repository = NodeRepository(session)
            await repository.initialize_profile(settings)
            await initialize_node_key(session, settings)
            await repository.seed_demo(settings)
            await bootstrap_identity_store(session, settings)
            await seed_demo_identity(session, settings)
            catalog = await seed_demo_catalog(session, settings)
            custody_a_id, custody_b_id = await seed_demo_responsibility(
                session,
                settings,
                warehouse_a_id=catalog.warehouse_a_id,
                warehouse_b_id=catalog.warehouse_b_id,
            )
            await seed_demo_inventory(
                session,
                settings,
                catalog=catalog,
                custody_a_id=custody_a_id,
                custody_b_id=custody_b_id,
            )
            await seed_demo_custody_continuity(
                session,
                settings,
                catalog=catalog,
            )
            await seed_demo_rights(
                session,
                settings,
                catalog=catalog,
            )
            await seed_demo_exchange(
                session,
                settings,
                catalog=catalog,
            )
            await seed_demo_risk(session, settings)
            await seed_demo_clearing(session, settings)
            await seed_demo_trust(session, settings)
            await seed_demo_compensation(session, settings)
            await seed_demo_solidarity(session, settings)
            await seed_demo_crisis(session, settings)
            await seed_demo_federation(session, settings)
            await seed_demo_inter_node_clearing(session, settings)
            await seed_demo_discovery(session, settings)
            await seed_demo_antifraud(session, settings)
            await session.commit()
    finally:
        await database.dispose()


async def run_worker(settings: Settings) -> None:
    database = Database.from_settings(settings)
    instance_id = uuid4()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):
            loop.add_signal_handler(signal_name, stop.set)

    logger.info(
        "worker_started",
        extra=event_fields(worker="outbox-worker", instance_id=str(instance_id)),
    )
    try:
        while not stop.is_set():
            try:
                async with database.session() as session:
                    expired = await expire_stale_reservations(
                        session,
                        settings=settings,
                        batch_size=settings.outbox_batch_size,
                    )
                    expired_clearing = await expire_stale_federated_prepares(
                        session,
                        settings=settings,
                        batch_size=settings.outbox_batch_size,
                    )
                    recovered_clearing = await recover_pending_federated_cycles(
                        session,
                        settings=settings,
                        batch_size=settings.federated_recovery_batch_size,
                    )
                    service_runtime_cleanup = await cleanup_service_client_runtime_state(session)
                    dispatch = await dispatch_outbox_batch(
                        session,
                        instance_id=instance_id,
                        batch_size=settings.outbox_batch_size,
                        lease_seconds=settings.outbox_lease_seconds,
                        max_attempts=settings.outbox_max_attempts,
                    )
                    await NodeRepository(session).record_worker_heartbeat(
                        worker_name="outbox-worker",
                        instance_id=instance_id,
                        release=settings.release,
                    )
                    await session.commit()
                    if (
                        service_runtime_cleanup.expired_tokens
                        or service_runtime_cleanup.deleted_tokens
                        or service_runtime_cleanup.deleted_rate_buckets
                    ):
                        logger.info(
                            "service_client_runtime_cleanup",
                            extra=event_fields(
                                worker="outbox-worker",
                                expired_tokens=service_runtime_cleanup.expired_tokens,
                                deleted_tokens=service_runtime_cleanup.deleted_tokens,
                                deleted_rate_buckets=(service_runtime_cleanup.deleted_rate_buckets),
                            ),
                        )
                    if recovered_clearing.attempted_cycles:
                        logger.info(
                            "federated_clearing_recovery_sweep",
                            extra=event_fields(
                                worker="outbox-worker",
                                attempted_cycles=recovered_clearing.attempted_cycles,
                                reconciled_cycles=recovered_clearing.reconciled_cycles,
                                pending_cycles=recovered_clearing.pending_cycles,
                                result_code=(
                                    "RECOVERED"
                                    if recovered_clearing.pending_cycles == 0
                                    else "PENDING_APPLY"
                                ),
                            ),
                        )
                    if expired_clearing.released_cycles:
                        logger.warning(
                            "federated_clearing_prepares_expired",
                            extra=event_fields(
                                worker="outbox-worker",
                                released_cycles=expired_clearing.released_cycles,
                                result_code="PREPARE_EXPIRED",
                            ),
                        )
                    if expired.peer_reservations or expired.purchase_intents:
                        logger.info(
                            "federation_reservations_expired",
                            extra=event_fields(
                                worker="outbox-worker",
                                peer_reservations=expired.peer_reservations,
                                purchase_intents=expired.purchase_intents,
                            ),
                        )
                    if dispatch.quarantined:
                        logger.error(
                            "outbox_messages_quarantined",
                            extra=event_fields(
                                worker="outbox-worker",
                                quarantined=dispatch.quarantined,
                                result_code="OUTBOX_QUARANTINED",
                            ),
                        )
            except Exception:
                logger.exception(
                    "worker_heartbeat_failed",
                    extra=event_fields(worker="outbox-worker", result_code="DATABASE_ERROR"),
                )
            try:
                await asyncio.wait_for(stop.wait(), timeout=settings.outbox_poll_seconds)
            except TimeoutError:
                continue
    finally:
        await database.dispose()
        logger.info("worker_stopped", extra=event_fields(worker="outbox-worker"))


async def worker_is_healthy(settings: Settings) -> bool:
    database = Database.from_settings(settings)
    try:
        async with database.session() as session:
            heartbeat = await NodeRepository(session).get_worker_heartbeat("outbox-worker")
        if heartbeat is None:
            return False
        age = (datetime.now(UTC) - heartbeat.last_seen_at).total_seconds()
        return age <= settings.worker_stale_after_seconds
    finally:
        await database.dispose()


async def verify_local_journal(settings: Settings) -> IntegrityReport:
    database = Database.from_settings(settings)
    try:
        async with database.session() as session:
            profile = await NodeRepository(session).get_profile(settings.node_code)
            if profile is None:
                raise RuntimeError(f"node profile {settings.node_code!r} is not initialized")
            return await verify_journal(session, profile.id)
    finally:
        await database.dispose()


async def get_operational_diagnostics(settings: Settings) -> dict[str, object]:
    database = Database.from_settings(settings)
    try:
        snapshot = await GetOperationalSnapshot(database).execute()
        return snapshot_payload(snapshot)
    finally:
        await database.dispose()


def _print_journal_report(report: IntegrityReport) -> None:
    print(
        json.dumps(
            {
                "ok": report.ok,
                "node_id": str(report.node_id),
                "checked_events": report.checked_events,
                "last_sequence": report.last_sequence,
                "last_event_hash": report.last_event_hash,
                "failures": [
                    {
                        "sequence": failure.sequence,
                        "event_id": str(failure.event_id),
                        "code": failure.code,
                    }
                    for failure in report.failures
                ],
            },
            ensure_ascii=True,
            separators=(",", ":"),
        )
    )


def export_openapi(output: Path, settings: Settings) -> None:
    from cooperative_clearing.main import create_app

    app = create_app(settings, manage_runtime=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="coopctl")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-node")
    commands.add_parser("bootstrap-identity")
    commands.add_parser("seed-demo")
    commands.add_parser("worker")
    commands.add_parser("worker-health")
    commands.add_parser("verify-journal")
    commands.add_parser("audit-local-clearing")
    stress = commands.add_parser("stress-clearing", help="Run offline synthetic stress tests")
    stress.add_argument("--seed", type=int, default=42)
    stress.add_argument("--members", type=int, default=100, metavar="50..200")
    stress.add_argument("--weeks", type=int, default=27, metavar="27..52")
    stress.add_argument(
        "--insurance", action="store_true", help="Run linked loss and refill trials"
    )
    stress.add_argument("--insurance-months", type=int, metavar="12..120")
    stress.add_argument(
        "--insurance-premiums", action="store_true", help="Compare four premium collection methods"
    )
    stress.add_argument(
        "--joint-crisis",
        action="store_true",
        help="Compare fixed and forward reserves under joint shortages",
    )
    stress.add_argument("--raw-cut-bps", type=int, metavar="BPS")
    stress.add_argument(
        "--coordinated", action="store_true", help="Coordinate inventory, demand and premiums"
    )
    stress.add_argument(
        "--balance-gains",
        action="store_true",
        help="Adapt the compensation reserve, sharing and insurance contributions",
    )
    for flag in ("sharing-window", "insurance-share-bps", "priority-bps"):
        stress.add_argument("--" + flag, type=int)
    stress.add_argument(
        "--track-demand", action="store_true", help="Track waiting buyers and recover lapsed orders"
    )
    stress.add_argument(
        "--prioritize-orders",
        action="store_true",
        help="Protect urgent demand and first-time buyers during order recovery",
    )
    stress.add_argument(
        "--forecast-demand",
        action="store_true",
        help="Reserve production for forecast orders before releasing spare lines",
    )
    for flag in (
        "forecast-window",
        "forecast-season",
        "forecast-horizon",
        "forecast-buffer-bps",
        "max-extra-lots",
    ):
        stress.add_argument("--" + flag, type=int)
    for flag in ("urgent-lots", "new-order-bps", "wait-cost-bps"):
        stress.add_argument("--" + flag, type=int)
    for flag, label in (
        ("first-months", "First order month"),
        ("urgent-by-buyer", "Urgent lots per month"),
        ("buyer-waits", "Waiting limit in months"),
    ):
        stress.add_argument(
            "--" + flag,
            type=int,
            nargs=12,
            metavar="N",
            help=label + " for each of the 12 buyers, in buyer order",
        )
    for flag in ("wait-months", "recovery-months", "reserve-cost-bps", "quiet-every"):
        stress.add_argument("--" + flag, type=int)
    stress.add_argument(
        "--share-gains",
        action="store_true",
        help="Compare purchasing-power protection, loss compensation and member dividends",
    )
    for flag in ("pool-bps", "protect-bps", "reserve-lots"):
        stress.add_argument("--" + flag, type=int)
    stress.add_argument(
        "--redistribute",
        action="store_true",
        help="Compare residual supplies with personal loss limits",
    )
    for flag in (
        "initial-stock",
        "storage-cost",
        "freight",
        "transfer-price",
        "loss-limit",
        "neighbors",
    ):
        stress.add_argument("--" + flag, type=int)
    stress.add_argument("--storage", type=int, metavar="LOTS")
    stress.add_argument("--discount-bps", type=int, metavar="BPS")
    stress.add_argument("--pace-bps", type=int, metavar="BPS")
    stress.add_argument("--demand-cut-bps", type=int, metavar="BPS")
    stress.add_argument("--reserve-bps", type=int, metavar="BPS")
    stress.add_argument("--premium-income", type=int, metavar="UNITS")
    stress.add_argument("--premium-surge", type=int, metavar="UNITS")
    stress.add_argument("--premium-buffer", type=int, metavar="UNITS")
    stress.add_argument("--premium-cap-bps", type=int, metavar="BPS")
    stress.add_argument(
        "--loss-coverage",
        action="store_true",
        help="Compare role, guarantee and proportional coverage over two incidents",
    )
    stress.add_argument(
        "--resilience",
        action="store_true",
        help="Compare 12 and 24 months of production, recurring contributions and supply shocks",
    )
    stress.add_argument(
        "--continuity",
        action="store_true",
        help="Compare earmarked recovery funds and backup suppliers under repeated failures",
    )
    stress.add_argument(
        "--restart",
        action="store_true",
        help="Compare staged funding, partial deliveries, shared losses and restart",
    )
    stress.add_argument(
        "--chain",
        action="store_true",
        help="Compare local income, buyer liquidity and failures after prepayment",
    )
    stress.add_argument(
        "--cycle",
        action="store_true",
        help="Compare funded repeat orders and replenishment over 84 days",
    )
    stress.add_argument(
        "--production",
        action="store_true",
        help="Evaluate shared inputs, costs and supplier payments over 84 days",
    )
    stress.add_argument(
        "--capacity",
        action="store_true",
        help="Compare supplier capacity and payment displacement on equal budgets",
    )
    stress.add_argument("--weekly", action="store_true", help="Include each weekly cutoff")
    stress.add_argument(
        "--workout",
        action="store_true",
        help="Compare repayment schedules, partial credit and counter-demand",
    )
    stress.add_argument(
        "--distress", action="store_true", help="Carry arrears and cash through a repeat shock"
    )
    stress.add_argument(
        "--recovery", action="store_true", help="Replay consecutive shocks before reserve recovery"
    )
    stress.add_argument(
        "--reserve", action="store_true", help="Test joint defaults and a shared pool"
    )
    stress.add_argument("--dependencies", action="store_true", help="Compare single-payer shocks")
    stress.add_argument(
        "--liquidity", action="store_true", help="Compare static, coverage and systemic limits"
    )
    stress.add_argument("--benchmark", action="store_true", help="Add oracle, load and timings")
    commands.add_parser("verify-restore-consistency")
    commands.add_parser("diagnostics")
    export = commands.add_parser("export-openapi")
    export.add_argument("--output", type=Path, required=True)
    return parser


def main() -> None:
    parser = _parser()
    args = parser.parse_args()
    if args.command == "stress-clearing":
        from cooperative_clearing.modules.clearing.stress.simulation import (
            InvalidStressParameters,
            run_stress,
        )

        options = {
            k: v
            for k, v in {
                "income": args.premium_income,
                "surge": args.premium_surge,
                "buffer": args.premium_buffer,
                "cap_bps": args.premium_cap_bps,
            }.items()
            if v is not None
        }
        joint_options = {
            k: v
            for k, v in {
                "raw_cut_bps": args.raw_cut_bps,
                "demand_cut_bps": args.demand_cut_bps,
                "reserve_bps": args.reserve_bps,
            }.items()
            if v is not None
        }
        coordination = {
            key: value
            for key in ("storage", "discount_bps", "pace_bps")
            if (value := getattr(args, key)) is not None
        }
        routing = {
            ("initial" if key == "initial_stock" else key): value
            for key in (
                "initial_stock",
                "storage_cost",
                "freight",
                "transfer_price",
                "loss_limit",
                "neighbors",
            )
            if (value := getattr(args, key)) is not None
        }
        sharing = {
            key: value
            for key in ("pool_bps", "protect_bps", "reserve_lots")
            if (value := getattr(args, key)) is not None
        }
        adaptive = {
            k: v
            for k, v in (
                ("window", args.sharing_window),
                ("insurance_bps", args.insurance_share_bps),
                ("priority_bps", args.priority_bps),
            )
            if v is not None
        }
        demand: dict[str, object] = {
            key: value
            for key in (
                "wait_months",
                "recovery_months",
                "reserve_cost_bps",
                "quiet_every",
                "buyer_waits",
            )
            if (value := getattr(args, key)) is not None
        }
        priorities: dict[str, object] = {
            k: v
            for k, v in (
                ("urgent_lots", args.urgent_lots),
                ("first_months", args.first_months),
                ("urgent_by_buyer", args.urgent_by_buyer),
                ("new_bps", args.new_order_bps),
                ("wait_cost_bps", args.wait_cost_bps),
            )
            if v is not None
        }
        forecast = {
            key: value
            for key, value in (
                ("window", args.forecast_window),
                ("season", args.forecast_season),
                ("horizon", args.forecast_horizon),
                ("buffer_bps", args.forecast_buffer_bps),
                ("max_extra", args.max_extra_lots),
            )
            if value is not None
        }
        if args.forecast_demand or forecast:
            priorities["forecast"] = forecast
        if args.prioritize_orders or priorities:
            demand["priority"] = priorities
        track = args.track_demand or bool(demand)
        balanced = args.balance_gains or bool(adaptive) or track
        shared = args.share_gains or bool(sharing) or balanced
        routed = args.redistribute or bool(routing) or shared
        coordinated = args.coordinated or bool(coordination) or routed
        joint = args.joint_crisis or bool(joint_options) or coordinated
        try:
            report = run_stress(
                seed=args.seed,
                members=args.members,
                weeks=args.weeks,
                details=args.weekly,
                dependencies=args.dependencies,
                liquidity=args.liquidity,
                reserve=args.reserve,
                recovery=args.recovery,
                distress=args.distress,
                workout=args.workout,
                capacity=args.capacity,
                production=args.production,
                cycle=args.cycle,
                chain=args.chain,
                restart=args.restart,
                continuity=args.continuity,
                resilience=args.resilience,
                loss_coverage=args.loss_coverage,
                insurance_months=args.insurance_months
                if args.insurance_months is not None
                else (60 if args.insurance else None),
                premium_options=options
                if args.insurance_premiums or (options and not joint)
                else None,
                joint_options={**options, **joint_options} if joint else None,
                coordination_options=coordination if coordinated else None,
                routing_options=routing if routed else None,
                sharing_options=sharing if shared else None,
                adaptive_sharing=adaptive if balanced else None,
                demand_options=demand if track else None,
                benchmark=args.benchmark,
            )
        except InvalidStressParameters as error:
            parser.error(str(error))
        print(json.dumps(report, indent=2, sort_keys=True))
        return
    settings = Settings(service_name="worker" if args.command.startswith("worker") else "api")
    configure_logging(
        level=settings.log_level,
        service=settings.service_name,
        release=settings.release,
        node_id=settings.node_code,
    )
    if args.command == "init-node":
        asyncio.run(initialize_node(settings))
    elif args.command == "bootstrap-identity":
        asyncio.run(initialize_identity(settings))
    elif args.command == "seed-demo":
        asyncio.run(seed_demo(settings))
    elif args.command == "worker":
        asyncio.run(run_worker(settings))
    elif args.command == "worker-health":
        raise SystemExit(0 if asyncio.run(worker_is_healthy(settings)) else 1)
    elif args.command == "verify-journal":
        journal_report = asyncio.run(verify_local_journal(settings))
        _print_journal_report(journal_report)
        raise SystemExit(0 if journal_report.ok else 1)
    elif args.command == "audit-local-clearing":
        clearing_report = asyncio.run(audit_local_clearing(settings))
        print(json.dumps(clearing_report, separators=(",", ":")))
        raise SystemExit(0 if clearing_report["ok"] else 1)
    elif args.command == "verify-restore-consistency":
        consistency_report = asyncio.run(verify_restore_consistency(settings))
        print(
            json.dumps(
                restore_consistency_payload(consistency_report),
                ensure_ascii=True,
                separators=(",", ":"),
            )
        )
        raise SystemExit(0 if consistency_report.ok else 1)
    elif args.command == "diagnostics":
        print(
            json.dumps(
                asyncio.run(get_operational_diagnostics(settings)),
                ensure_ascii=True,
                separators=(",", ":"),
            )
        )
    elif args.command == "export-openapi":
        export_openapi(args.output, settings)
