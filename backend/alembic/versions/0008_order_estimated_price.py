"""Add server-computed estimated_price_inr and price_breakdown columns on orders."""
from alembic import op
import sqlalchemy as sa

revision = "0008_order_estimated_price"
down_revision = "0007_auto_dispatch_offers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("estimated_price_inr", sa.Float(), nullable=True))
    op.add_column("orders", sa.Column("price_breakdown", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "price_breakdown")
    op.drop_column("orders", "estimated_price_inr")
