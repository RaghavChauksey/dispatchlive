"""Add exact shift_started_at column on riders table (Phase 5)."""
from alembic import op
import sqlalchemy as sa

revision = "0010_rider_shift_started_at"
down_revision = "0009_model_versions_shadow"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("riders", sa.Column("shift_started_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("riders", "shift_started_at")
