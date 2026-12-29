"""Tests for editing a curated meal and shaping it for the public pages."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.enums import ApprovalStatus, MealType
from app.models import CuratedMeal
from app.schemas.admin import AdminMealUpdate
from app.services.meal_service import MealService, public_card, public_detail

# --- apply_edit -------------------------------------------------------------------


async def _add_pending(
    session: AsyncSession, *, name: str, description: str, tags: list[str]
) -> CuratedMeal:
    meal = CuratedMeal(
        name=name,
        meal_type=MealType.DINNER,
        description=description,
        ingredients=[{"name": "courgette", "category": "vegetable"}],
        recipe=["Cook it."],
        tags=tags,
        approval_status=ApprovalStatus.PENDING,
    )
    session.add(meal)
    await session.flush()
    return meal


def _update(meal: CuratedMeal, **overrides: object) -> AdminMealUpdate:
    base: dict[str, object] = {
        "name": meal.name,
        "description": meal.description,
        "ingredients": [{"name": "courgette", "category": "vegetable"}],
        "recipe": ["Cook it."],
        "tags": list(meal.tags),
    }
    base.update(overrides)
    return AdminMealUpdate.model_validate(base)


async def test_apply_edit_updates_the_name(session: AsyncSession) -> None:
    meal = await _add_pending(session, name="Old name", description="old description", tags=["a"])

    await MealService(session).apply_edit(
        meal, _update(meal, name="A brand new name"), unverified=[], cautioned=[]
    )

    assert meal.name == "A brand new name"


async def test_apply_edit_updates_the_ingredients_and_their_flags(session: AsyncSession) -> None:
    meal = await _add_pending(
        session, name="Stable name", description="stable description", tags=["a"]
    )

    await MealService(session).apply_edit(
        meal,
        _update(meal, ingredients=[{"name": "buckwheat", "category": "grain"}]),
        unverified=["buckwheat"],
        cautioned=[],
    )

    assert [item["name"] for item in meal.ingredients] == ["buckwheat"]
    assert meal.unverified_ingredients == ["buckwheat"]


# --- the public shapes ------------------------------------------------------------


async def test_public_detail_hides_the_review_notes(session: AsyncSession) -> None:
    meal = await _add_pending(session, name="Salad", description="raw", tags=[])
    meal.unverified_ingredients = ["mystery spice"]
    meal.cautioned_ingredients = []

    detail = public_detail(meal)

    assert "unverified_ingredients" not in detail.model_dump()


async def test_public_card_flags_absent_content(session: AsyncSession) -> None:
    meal = await _add_pending(session, name="Bare", description="raw", tags=[])
    meal.recipe = None

    card = public_card(meal)

    assert card.has_recipe is False
