"""drop the daily board, the generation settings and the composer's meal columns

Revision ID: 284f0fe2559f
Revises: d5a3c7e91b40
Create Date: 2026-12-29 19:47:33.767481

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "284f0fe2559f"
down_revision: str | Sequence[str] | None = "d5a3c7e91b40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("generation_settings")
    op.drop_table("daily_suggestions")
    op.drop_column("curated_meals", "reasoning_trace")
    op.drop_column("curated_meals", "usage")
    op.drop_column("curated_meals", "model")


def downgrade() -> None:
    op.add_column(
        "curated_meals",
        sa.Column("model", sa.String(), server_default="manual", nullable=False),
    )
    op.alter_column("curated_meals", "model", server_default=None)
    op.add_column("curated_meals", sa.Column("usage", JSONB(), nullable=True))
    op.add_column(
        "curated_meals",
        sa.Column("reasoning_trace", JSONB(), server_default=sa.text("'[]'"), nullable=False),
    )
    op.create_table(
        "daily_suggestions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("suggestion_date", sa.Date(), nullable=False),
        sa.Column("meal_type", sa.String(length=16), nullable=False),
        sa.Column("content", JSONB(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("usage", JSONB(), nullable=True),
        sa.Column("reasoning_trace", JSONB(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("reveal_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "approval_status", sa.String(length=16), server_default="pending", nullable=False
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "meal_type IN ('breakfast', 'lunch', 'dinner', 'snack')",
            name=op.f("ck_daily_suggestions_meal_type"),
        ),
        sa.CheckConstraint(
            "approval_status IN ('pending', 'approved', 'rejected')",
            name=op.f("ck_daily_suggestions_approval_status"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_daily_suggestions"),
        sa.UniqueConstraint(
            "suggestion_date", "meal_type", name="uq_daily_suggestions_date_meal_type"
        ),
    )
    op.create_table(
        "generation_settings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("composer_provider", sa.String(), nullable=True),
        sa.Column("composer_model", sa.String(), nullable=True),
        sa.Column("updated_by", sa.String(), nullable=True),
        sa.Column("is_singleton", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_generation_settings"),
        sa.UniqueConstraint("is_singleton", name="uq_generation_settings_singleton"),
    )
