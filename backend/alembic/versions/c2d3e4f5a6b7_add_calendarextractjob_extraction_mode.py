"""add extraction_mode to calendarextractjob

Revision ID: c2d3e4f5a6b7
Revises: c1d2e3f4a5b6
Create Date: 2026-12-09

Records which path produced a Competitive Calendar Extraction job's rows:
"text" (pdfplumber text layer) or "vision" (page images, used when the
text layer is unreadable). Nullable, no backfill: existing rows read NULL,
which means "text".
"""
from alembic import op
import sqlalchemy as sa

revision = 'c2d3e4f5a6b7'
down_revision = 'c1d2e3f4a5b6'
branch_labels = None
depends_on = None


def _column_names(inspector, table_name):
    return {col["name"] for col in inspector.get_columns(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("calendarextractjob") and \
            "extraction_mode" not in _column_names(inspector, "calendarextractjob"):
        op.add_column(
            "calendarextractjob", sa.Column("extraction_mode", sa.String(), nullable=True)
        )


def downgrade() -> None:
    op.drop_column("calendarextractjob", "extraction_mode")
