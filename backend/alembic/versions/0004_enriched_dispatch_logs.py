"""Enrich dispatch_decision_logs, add assignment_outcomes, and add order rating/tip fields."""
from alembic import op
import sqlalchemy as sa

revision = "0004_enriched_dispatch_logs"
down_revision = "0003_auth_invites_rider_apps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("customer_rating", sa.Integer(), nullable=True))
    op.add_column("orders", sa.Column("customer_tip", sa.Float(), nullable=True))
    op.add_column("orders", sa.Column("customer_feedback", sa.Text(), nullable=True))

    op.add_column("dispatch_decision_logs", sa.Column("chosen_vehicle_type", sa.String(50), nullable=True))
    op.add_column("dispatch_decision_logs", sa.Column("solver_used", sa.String(64), nullable=True))
    op.add_column("dispatch_decision_logs", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column("dispatch_decision_logs", sa.Column("route_id", sa.String(80), nullable=True))
    op.add_column("dispatch_decision_logs", sa.Column("route_summary", sa.JSON(), nullable=True))
    op.add_column("dispatch_decision_logs", sa.Column("traffic_snapshot", sa.JSON(), nullable=True))
    op.add_column("dispatch_decision_logs", sa.Column("weather_snapshot", sa.JSON(), nullable=True))
    op.add_column("dispatch_decision_logs", sa.Column("cost_breakdown", sa.JSON(), nullable=True))
    op.add_column("dispatch_decision_logs", sa.Column("safety_gates_fired", sa.JSON(), nullable=True))
    op.add_column("dispatch_decision_logs", sa.Column("override_reason", sa.Text(), nullable=True))

    op.create_table(
        "assignment_outcomes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), sa.ForeignKey("organisations.id"), nullable=False),
        sa.Column("decision_log_id", sa.String(36), sa.ForeignKey("dispatch_decision_logs.id"), nullable=True),
        sa.Column("order_id", sa.String(36), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("rider_id", sa.String(36), sa.ForeignKey("riders.id"), nullable=True),
        sa.Column("final_status", sa.String(32), nullable=False),
        sa.Column("actual_duration_min", sa.Float(), nullable=True),
        sa.Column("on_time", sa.Boolean(), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_assignment_outcomes_org_created", "assignment_outcomes", ["org_id", "created_at"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE assignment_outcomes ENABLE ROW LEVEL SECURITY;")
        op.execute("ALTER TABLE assignment_outcomes FORCE ROW LEVEL SECURITY;")
        op.execute(
            """
            CREATE POLICY assignment_outcomes_tenant_isolation ON assignment_outcomes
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
        # Immutable append-only trigger for assignment_outcomes
        op.execute(
            """
            CREATE TRIGGER trg_assignment_outcomes_no_update_delete
            BEFORE UPDATE OR DELETE ON assignment_outcomes
            FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();
            """
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_assignment_outcomes_no_update_delete ON assignment_outcomes;")
    op.drop_table("assignment_outcomes")
    for col in (
        "override_reason", "safety_gates_fired", "cost_breakdown", "weather_snapshot",
        "traffic_snapshot", "route_summary", "route_id", "confidence", "solver_used", "chosen_vehicle_type",
    ):
        op.drop_column("dispatch_decision_logs", col)
    for col in ("customer_feedback", "customer_tip", "customer_rating"):
        op.drop_column("orders", col)
