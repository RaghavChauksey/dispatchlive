"""Add dispatch_mode to organisations and create dispatch_decision_logs for manual & AI/ML allotment tracking."""
from alembic import op
import sqlalchemy as sa

revision = "0002_dispatch_ai_logs"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organisations",
        sa.Column("dispatch_mode", sa.String(24), nullable=False, server_default="ai_suggest"),
    )

    op.create_table(
        "dispatch_decision_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("order_id", sa.String(36), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("rider_id", sa.String(36), sa.ForeignKey("riders.id"), nullable=True),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("model_version", sa.String(64), nullable=True),
        sa.Column("predicted_score", sa.Float(), nullable=True),
        sa.Column("predicted_eta_min", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("feature_snapshot", sa.JSON(), nullable=True),
        sa.Column("rejected_riders", sa.JSON(), nullable=True),
        sa.Column("decided_by", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_dispatch_decision_org_created", "dispatch_decision_logs", ["org_id", "created_at"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE dispatch_decision_logs ENABLE ROW LEVEL SECURITY;")
        op.execute("ALTER TABLE dispatch_decision_logs FORCE ROW LEVEL SECURITY;")
        op.execute(
            """
            CREATE POLICY dispatch_decision_logs_tenant_isolation ON dispatch_decision_logs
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
    op.drop_table("dispatch_decision_logs")
    op.drop_column("organisations", "dispatch_mode")
