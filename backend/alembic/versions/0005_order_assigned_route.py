"""Add assigned_route JSON column on orders to persist auto-plotted fastest path on allotment."""
from alembic import op
import sqlalchemy as sa

revision = "0005_order_assigned_route"
down_revision = "0004_enriched_dispatch_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("assigned_route", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "assigned_route")
