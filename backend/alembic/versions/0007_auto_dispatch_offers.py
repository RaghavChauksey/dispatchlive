"""Add dispatch_offers table and auto-dispatch queue / manual-override fields on orders."""
from alembic import op
import sqlalchemy as sa

revision = "0007_auto_dispatch_offers"
down_revision = "0006_bulky_narrow_cost_cod"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("dispatch_queue_state", sa.String(24), nullable=False, server_default="auto_eligible"))
    op.add_column("orders", sa.Column("manual_override", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("orders", sa.Column("override_reason", sa.Text(), nullable=True))

    op.create_table(
        "dispatch_offers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("order_id", sa.String(36), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("rider_id", sa.String(36), sa.ForeignKey("riders.id"), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("solver_used", sa.String(64), nullable=True),
        sa.Column("model_version", sa.String(64), nullable=True),
        sa.Column("predicted_score", sa.Float(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("eta_minutes", sa.Integer(), nullable=True),
        sa.Column("cost_breakdown", sa.JSON(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_dispatch_offers_org_status", "dispatch_offers", ["org_id", "status"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE dispatch_offers ENABLE ROW LEVEL SECURITY;")
        op.execute("ALTER TABLE dispatch_offers FORCE ROW LEVEL SECURITY;")
        op.execute(
            """
            CREATE POLICY dispatch_offers_tenant_isolation ON dispatch_offers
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
    op.drop_table("dispatch_offers")
    op.drop_column("orders", "override_reason")
    op.drop_column("orders", "manual_override")
    op.drop_column("orders", "dispatch_queue_state")
