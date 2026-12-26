"""Private budget inputs bound to a signed risk policy."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0041_liquidity_plans"
down_revision = "0040_clearing_allocations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "risk_policies",
        sa.Column("liquidity_plan", postgresql.JSONB(), nullable=True),
        schema="risk",
    )
    op.execute("""
        ALTER TABLE risk.risk_policies ADD CONSTRAINT ck_liquidity_consistent
        CHECK ((terms_payload ? 'liquidity') = (liquidity_plan IS NOT NULL))
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM risk.risk_policies WHERE liquidity_plan IS NOT NULL) THEN
            RAISE EXCEPTION 'Cannot discard the budget inputs of signed liquidity policies';
          END IF;
        END $$;
    """)
    op.drop_column("risk_policies", "liquidity_plan", schema="risk")
