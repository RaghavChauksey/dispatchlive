"""Add bulky, narrow_lane, per-vehicle cost overrides, and cod_deposits settlement table."""
from alembic import op
import sqlalchemy as sa

revision = "0006_bulky_narrow_cost_cod"
down_revision = "0005_order_assigned_route"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("is_bulky", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("orders", sa.Column("narrow_lane", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("vehicles", sa.Column("base_fare_inr", sa.Float(), nullable=True))
    op.add_column("vehicles", sa.Column("cost_per_km_inr", sa.Float(), nullable=True))
    op.add_column("vehicles", sa.Column("cost_per_min_inr", sa.Float(), nullable=True))
    op.alter_column("cod_ledger", "order_id", nullable=True)

    op.create_table(
        "cod_deposits",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("rider_id", sa.String(36), sa.ForeignKey("riders.id"), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("reference_note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("submitted_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("reviewed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE cod_deposits ENABLE ROW LEVEL SECURITY;")
        op.execute("ALTER TABLE cod_deposits FORCE ROW LEVEL SECURITY;")
        op.execute(
            """
            CREATE POLICY cod_deposits_tenant_isolation ON cod_deposits
            USING (
                current_setting('app.bypass_rls', true) = 'true'
                OR org_id = current_setting('app.current_org_id', true)
            )
            WITH CHECK (
                current_setting('app.bypass_rls', true) = 'true'
                OR org_id = current_setting('app.current_org_id', true)
            );
            """
        )


def downgrade() -> None:
    op.drop_table("cod_deposits")
    op.drop_column("vehicles", "cost_per_min_inr")
    op.drop_column("vehicles", "cost_per_km_inr")
    op.drop_column("vehicles", "base_fare_inr")
    op.drop_column("orders", "narrow_lane")
    op.drop_column("orders", "is_bulky")
