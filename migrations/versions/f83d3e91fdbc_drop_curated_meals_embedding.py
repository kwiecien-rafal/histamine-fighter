"""drop curated meals embedding

Revision ID: f83d3e91fdbc
Revises: c4872161566a
Create Date: 2026-12-29 21:37:06.824574

Nothing searches meals by similarity any more. The downgrade adds the column back as NOT
NULL with no default, so it works only while curated_meals is empty.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "f83d3e91fdbc"
down_revision: str | Sequence[str] | None = "c4872161566a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("curated_meals", "embedding")


def downgrade() -> None:
    op.add_column("curated_meals", sa.Column("embedding", Vector(384), nullable=False))
