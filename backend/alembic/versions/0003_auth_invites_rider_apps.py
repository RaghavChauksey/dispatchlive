"""Add staff_invites and rider_applications tables for hardened registration & onboarding."""
from alembic import op
import sqlalchemy as sa

revision = "0003_auth_invites_rider_apps"
down_revision = "0002_dispatch_ai_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "staff_invites",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("role_name", sa.String(50), nullable=False),
        sa.Column("token_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_staff_invites_token_hash", "staff_invites", ["token_hash"])

    op.create_table(
        "rider_applications",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("vehicle_type", sa.String(50), nullable=False, server_default="ev_scooter"),
        sa.Column("plate_number", sa.String(50), nullable=False),
        sa.Column("capacity_kg", sa.Float(), nullable=False, server_default="30"),
        sa.Column("capacity_vol", sa.Float(), nullable=False, server_default="0.4"),
        sa.Column("cold_chain", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("license_number", sa.String(80), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("reviewed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    if op.get_bind().dialect.name == "postgresql":
        for tbl in ("staff_invites", "rider_applications"):
            op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
            op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")
            op.execute(
                f"""
                CREATE POLICY {tbl}_tenant_isolation ON {tbl}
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
    op.drop_table("rider_applications")
    op.drop_table("staff_invites")
