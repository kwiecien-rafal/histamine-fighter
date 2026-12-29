"""drop lookup caches

Revision ID: c4872161566a
Revises: 323c9c814cfe
Create Date: 2026-12-29 21:15:58.055908

Every dish lookup now runs fresh. The downgrade restores the schema, not the deleted rows.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "c4872161566a"
down_revision: str | Sequence[str] | None = "323c9c814cfe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("lookup_rewrite_cache")
    op.drop_table("lookup_assessment_cache")
    op.drop_table("lookup_proposal_cache")


def downgrade() -> None:
    op.create_table(
        "lookup_proposal_cache",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dish_key", sa.String(), nullable=False),
        sa.Column("response", JSONB(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lookup_proposal_cache")),
        sa.UniqueConstraint("dish_key", name=op.f("uq_lookup_proposal_cache_dish_key")),
    )
    op.create_index(
        op.f("ix_lookup_proposal_cache_expires_at"), "lookup_proposal_cache", ["expires_at"]
    )
    op.create_table(
        "lookup_assessment_cache",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dish_key", sa.String(), nullable=False),
        sa.Column("ingredients_hash", sa.String(), nullable=False),
        sa.Column("response", JSONB(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("grounding_hash", sa.String(), nullable=False),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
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
            "verdict IN ('safe', 'depends', 'avoid')",
            name=op.f("ck_lookup_assessment_cache_safety_level"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lookup_assessment_cache")),
        sa.UniqueConstraint(
            "dish_key",
            "ingredients_hash",
            name="uq_lookup_assessment_cache_dish_ingredients",
        ),
    )
    op.create_index(
        op.f("ix_lookup_assessment_cache_expires_at"), "lookup_assessment_cache", ["expires_at"]
    )
    op.create_table(
        "lookup_rewrite_cache",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dish_key", sa.String(), nullable=False),
        sa.Column("ingredients_hash", sa.String(), nullable=False),
        sa.Column("response", JSONB(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("grounding_hash", sa.String(), nullable=False),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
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
            "verdict IN ('safe', 'depends', 'avoid')",
            name=op.f("ck_lookup_rewrite_cache_safety_level"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lookup_rewrite_cache")),
        sa.UniqueConstraint(
            "dish_key",
            "ingredients_hash",
            name="uq_lookup_rewrite_cache_dish_ingredients",
        ),
    )
    op.create_index(
        op.f("ix_lookup_rewrite_cache_expires_at"), "lookup_rewrite_cache", ["expires_at"]
    )
