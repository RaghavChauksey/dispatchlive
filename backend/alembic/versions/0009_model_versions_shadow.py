"""Add model_versions registry table and shadow_prediction JSON column on dispatch_decision_logs."""
from alembic import op
import sqlalchemy as sa

revision = "0009_model_versions_shadow"
down_revision = "0008_order_estimated_price"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("dispatch_decision_logs", sa.Column("shadow_prediction", sa.JSON(), nullable=True))
    op.create_table(
        "model_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("version", sa.String(80), nullable=False),
        sa.Column("data_origin", sa.String(40), nullable=False, server_default="baseline-synthetic"),
        sa.Column("status", sa.String(24), nullable=False, server_default="shadow"),
        sa.Column("metrics", sa.JSON(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("promoted_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("promoted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE model_versions ENABLE ROW LEVEL SECURITY;")
        op.execute("ALTER TABLE model_versions FORCE ROW LEVEL SECURITY;")
        op.execute(
            """
            CREATE POLICY model_versions_tenant_isolation ON model_versions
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
    op.drop_table("model_versions")
    op.drop_column("dispatch_decision_logs", "shadow_prediction")
