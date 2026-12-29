"""initial schema

Revision ID: 67a1bfd7c930
Revises:
Create Date: 2026-12-29 21:46:38.526851

The pg_trgm extension backs fuzzy ingredient matching and has to exist before the trigram
index is created. The downgrade leaves it installed in case other objects rely on it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision: str = "67a1bfd7c930"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "curated_meals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("meal_type", sa.String(length=16), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("ingredients", JSONB(), nullable=False),
        sa.Column("recipe", JSONB(), nullable=True),
        sa.Column("tags", ARRAY(sa.String()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column(
            "unverified_ingredients",
            ARRAY(sa.String()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "cautioned_ingredients",
            JSONB(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "approval_status",
            sa.String(length=16),
            server_default="pending",
            nullable=False,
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
            name=op.f("ck_curated_meals_meal_type"),
        ),
        sa.CheckConstraint(
            "approval_status IN ('pending', 'approved', 'rejected')",
            name=op.f("ck_curated_meals_approval_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_curated_meals")),
    )
    op.create_index(op.f("ix_curated_meals_approval_status"), "curated_meals", ["approval_status"])
    op.create_table(
        "histamine_ingredients",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("normalized_name", sa.String(), nullable=False),
        sa.Column("compatibility", sa.String(length=24), nullable=True),
        sa.Column(
            "mechanisms",
            ARRAY(sa.String(length=16)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("category", sa.String(), nullable=True),
        sa.Column("is_category", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("aliases", ARRAY(sa.String()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column(
            "normalized_aliases",
            ARRAY(sa.String()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("notes", sa.String(), nullable=True),
        sa.Column("sources", ARRAY(sa.String()), nullable=False),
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
            "compatibility IN ('well_tolerated', 'moderately_compatible', "
            "'incompatible', 'poorly_tolerated')",
            name=op.f("ck_histamine_ingredients_compatibility"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_histamine_ingredients")),
        sa.UniqueConstraint(
            "normalized_name", name=op.f("uq_histamine_ingredients_normalized_name")
        ),
    )
    op.create_index(
        "ix_histamine_ingredients_normalized_name_trgm",
        "histamine_ingredients",
        ["normalized_name"],
        postgresql_using="gin",
        postgresql_ops={"normalized_name": "gin_trgm_ops"},
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=True),
        sa.Column("token_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("role", sa.String(length=16), server_default="user", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
        sa.CheckConstraint("role IN ('user', 'admin')", name=op.f("ck_users_role")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
    )
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)


def downgrade() -> None:
    op.drop_table("users")
    op.drop_table("histamine_ingredients")
    op.drop_table("curated_meals")
