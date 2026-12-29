"""The curated meal pool: what the public pages read, and what the admin panel writes.

Public reads return approved rows only. A hand-written or edited meal is checked against
the ingredient index before it is stored, and stays pending until an admin approves it.
"""

from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.enums import ApprovalStatus, MealType
from app.models import CuratedMeal
from app.schemas.admin import AdminMealCreate, AdminMealUpdate
from app.schemas.meal import (
    CautionedIngredient,
    ProposedIngredient,
    PublicMealCard,
    PublicMealDetail,
)
from app.services.ingredient_service import IngredientService
from app.services.meal_edit import (
    EditTargetMissing,
    EditTargetNotPending,
    ensure_safe,
    verify_edit,
)

log = structlog.get_logger(__name__)


class MealService:
    """Reads the approved meal pool, and stores hand-written pending meals.

    Never commits.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_approved(
        self, *, meal_type: MealType | None = None, limit: int, offset: int = 0
    ) -> tuple[list[CuratedMeal], int]:
        """One page of approved meals for the public browse, plus the total that match."""
        filters = [CuratedMeal.approval_status == ApprovalStatus.APPROVED]
        if meal_type is not None:
            filters.append(CuratedMeal.meal_type == meal_type)

        total = await self._session.scalar(
            select(func.count()).select_from(CuratedMeal).where(*filters)
        )
        stmt = (
            select(CuratedMeal)
            .where(*filters)
            .order_by(CuratedMeal.created_at.desc(), CuratedMeal.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total or 0

    async def get_approved(self, meal_id: UUID) -> CuratedMeal | None:
        """One approved meal by id for the public detail, or None when it is not public."""
        stmt = select(CuratedMeal).where(
            CuratedMeal.id == meal_id,
            CuratedMeal.approval_status == ApprovalStatus.APPROVED,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def store_manual(
        self,
        fields: AdminMealCreate,
        *,
        unverified: list[str],
        cautioned: list[CautionedIngredient],
        actor: str,
    ) -> CuratedMeal:
        """Build a hand-written meal as a pending curated row."""
        row = CuratedMeal(
            name=fields.name,
            meal_type=fields.meal_type,
            description=fields.description,
            ingredients=[ingredient.model_dump() for ingredient in fields.ingredients],
            recipe=fields.recipe,
            tags=fields.tags,
            unverified_ingredients=unverified,
            cautioned_ingredients=[item.model_dump() for item in cautioned],
            approval_status=ApprovalStatus.PENDING,
        )
        self._session.add(row)
        log.info(
            "meal.created_manual", actor=actor, name=fields.name, meal_type=fields.meal_type.value
        )
        return row

    async def get(self, meal_id: UUID) -> CuratedMeal | None:
        """Return one curated meal by id, or None when there is no match."""
        return await self._session.get(CuratedMeal, meal_id)

    async def create_manual(
        self,
        payload: AdminMealCreate,
        *,
        actor: str,
        ingredients: IngredientService,
    ) -> CuratedMeal:
        """Store a hand-written meal as pending, once the index gate lets it through."""
        verification = await verify_edit(ingredients, payload)
        confirmed_flags = ensure_safe(verification, confirmed=payload.confirm_flagged)
        row = await self.store_manual(
            payload,
            unverified=verification.unverified + confirmed_flags,
            cautioned=verification.cautioned,
            actor=actor,
        )
        await self._session.flush()
        return row

    async def edit_pending(
        self,
        meal_id: UUID,
        payload: AdminMealUpdate,
        *,
        ingredients: IngredientService,
    ) -> CuratedMeal:
        """Rewrite a pending curated meal, re-verified against the index before saving."""
        meal = await self.get(meal_id)
        if meal is None:
            raise EditTargetMissing("Meal not found.")
        if meal.approval_status is not ApprovalStatus.PENDING:
            raise EditTargetNotPending("Only a pending meal can be edited.")
        verification = await verify_edit(ingredients, payload)
        confirmed_flags = ensure_safe(verification, confirmed=payload.confirm_flagged)
        await self.apply_edit(
            meal,
            payload,
            unverified=verification.unverified + confirmed_flags,
            cautioned=verification.cautioned,
        )
        return meal

    async def apply_edit(
        self,
        meal: CuratedMeal,
        payload: AdminMealUpdate,
        *,
        unverified: list[str],
        cautioned: list[CautionedIngredient],
    ) -> None:
        """Apply a verified edit to a curated row."""
        meal.name = payload.name
        meal.description = payload.description
        meal.ingredients = [item.model_dump() for item in payload.ingredients]
        meal.recipe = payload.recipe
        meal.tags = payload.tags
        meal.unverified_ingredients = unverified
        meal.cautioned_ingredients = [item.model_dump() for item in cautioned]


def public_card(row: CuratedMeal) -> PublicMealCard:
    """Shape an approved row into its lean browse-list card (no recipe shipped)."""
    return PublicMealCard(
        id=row.id,
        meal_type=row.meal_type,
        name=row.name,
        description=row.description,
        tags=list(row.tags),
        has_recipe=bool(row.recipe),
    )


def public_detail(row: CuratedMeal) -> PublicMealDetail:
    """Shape an approved row into its full public detail."""
    return PublicMealDetail(
        id=row.id,
        meal_type=row.meal_type,
        name=row.name,
        description=row.description,
        ingredients=[ProposedIngredient.model_validate(item) for item in row.ingredients],
        recipe=row.recipe,
        tags=list(row.tags),
        cautioned_ingredients=[
            CautionedIngredient.model_validate(item) for item in row.cautioned_ingredients
        ],
    )
