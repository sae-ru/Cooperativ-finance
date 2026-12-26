"""Allow allocation-based clearing without changing existing policy records."""

from alembic import op

revision = "0040_clearing_allocations"
down_revision = "0039_participant_address_events"
branch_labels = None
depends_on = None


def _set_versions(condition: str) -> None:
    for schema, table in (
        ("exchange", "clearing_policies"),
        ("federation", "federated_clearing_policies"),
    ):
        name = op.f(f"ck_{table}_algorithm_version_allowed")
        op.drop_constraint(name, table, schema=schema, type_="check")
        op.create_check_constraint(name, table, condition, schema=schema)


def _entry_amounts(before: str) -> None:
    name = op.f("ck_clearing_entries_amounts_bounded")
    op.drop_constraint(name, "clearing_entries", schema="exchange", type_="check")
    op.create_check_constraint(
        name,
        "clearing_entries",
        f"({before}) AND cleared_amount >= 0 AND amount_after >= 0 "
        "AND cleared_amount <= amount_before AND amount_after = amount_before - cleared_amount",
        schema="exchange",
    )


def upgrade() -> None:
    _set_versions("algorithm_version IN ('1.0.0', '1.1.0')")
    _entry_amounts("amount_before > 0 OR (amount_before = 0 AND inclusion_status = 'EXCLUDED')")
    # Enforce the new invariants on every write. Old signed cycles may contain
    # the very inconsistencies the audit command is intended to diagnose.
    op.create_check_constraint(
        op.f("ck_clearing_entries_allocation_evidence"),
        "clearing_entries",
        "jsonb_typeof(allocations) = 'array' AND "
        "((cleared_amount = 0 AND jsonb_array_length(allocations) = 0) OR "
        "(inclusion_status = 'INCLUDED' AND cleared_amount > 0 AND jsonb_array_length(allocations) > 0))",
        schema="exchange",
        postgresql_not_valid=True,
    )
    op.create_check_constraint(
        op.f("ck_clearing_positions_conserved"),
        "clearing_positions",
        "incoming_cleared = outgoing_cleared AND net_before = net_after "
        "AND incoming_after = incoming_before - incoming_cleared "
        "AND outgoing_after = outgoing_before - outgoing_cleared "
        "AND net_before = incoming_before - outgoing_before",
        schema="exchange",
        postgresql_not_valid=True,
    )


def downgrade() -> None:
    # PostgreSQL validates both constraints within the same transaction. If a new
    # policy exists, fail without changing its signed terms or dropping its history.
    _set_versions("algorithm_version = '1.0.0'")
    _entry_amounts("amount_before > 0")
    op.drop_constraint(
        op.f("ck_clearing_positions_conserved"),
        "clearing_positions",
        schema="exchange",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_clearing_entries_allocation_evidence"),
        "clearing_entries",
        schema="exchange",
        type_="check",
    )
