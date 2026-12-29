"""Row factories shared by the server-rendered page tests.

These build the smallest rows that still exercise every branch a template has: a recipe
and a caution note render differently from their absence.
"""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.embeddings import EMBEDDING_DIM
from app.enums import ApprovalStatus, MealType
from app.models import CuratedMeal

ZERO_VECTOR = [0.0] * EMBEDDING_DIM


async def add_curated_meal(
    session: AsyncSession,
    *,
    name: str = "Courgette ribbon salad",
    meal_type: MealType = MealType.LUNCH,
    approval_status: ApprovalStatus = ApprovalStatus.APPROVED,
    cautioned: list[dict[str, str]] | None = None,
    created_at: datetime | None = None,
) -> CuratedMeal:
    """An approved curated meal carrying a recipe and tags."""
    meal = CuratedMeal(
        name=name,
        meal_type=meal_type,
        description="raw courgette ribbons with olive oil and fresh herbs",
        ingredients=[{"name": "courgette", "category": "vegetable"}],
        recipe=["Peel into ribbons.", "Toss with oil and herbs."],
        tags=["fresh"],
        unverified_ingredients=[],
        cautioned_ingredients=cautioned or [],
        approval_status=approval_status,
        embedding=ZERO_VECTOR,
    )
    # now() is transaction-scoped in Postgres, so an explicit stamp is the only way
    # to give a batch of rows a deterministic browse order.
    if created_at is not None:
        meal.created_at = created_at
    session.add(meal)
    await session.flush()
    return meal
