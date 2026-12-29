"""Request and response schemas for the admin gate."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.enums import ApprovalStatus, MealType

# The redundant alias marks a deliberate re-export: the email bound moved to
# schemas/auth.py when public login landed, but admin importers keep working.
from app.schemas.auth import MAX_EMAIL_CHARS as MAX_EMAIL_CHARS
from app.schemas.meal import (
    MAX_DESCRIPTION_CHARS,
    MAX_DISH_CHARS,
    CautionedIngredient,
    ProposedIngredient,
    normalize_dish_text,
    normalize_ingredients,
    normalize_recipe,
    normalize_tags,
)

# Generous bound: just enough to reject an absurd payload. A password over bcrypt's
# 72-byte limit is allowed through and simply fails verification, never matching a
# stored hash, so login stays a clean 401 rather than a 500.
MAX_PASSWORD_CHARS = 128


class AdminLoginRequest(BaseModel):
    """Admin credentials exchanged for an access token."""

    email: str = Field(min_length=1, max_length=MAX_EMAIL_CHARS)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_CHARS)


class AdminMealRead(BaseModel):
    """One curated meal as the review queue shows it.

    Carries the full ingredient list and what the index check recorded, so the admin
    reviews the whole meal rather than approving a bare title.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    meal_type: MealType
    description: str
    ingredients: list[ProposedIngredient]
    recipe: list[str] | None
    tags: list[str]
    unverified_ingredients: list[str]
    cautioned_ingredients: list[CautionedIngredient]
    approval_status: ApprovalStatus
    approved_at: datetime | None
    approved_by: str | None
    created_at: datetime


def _ingredient_pair(item: object) -> tuple[str, str | None]:
    """Pull a (name, category) pair from a raw edit ingredient for shared normalization."""
    if isinstance(item, ProposedIngredient):
        return item.name, item.category
    if isinstance(item, dict):
        name = item.get("name")
        category = item.get("category")
        return (name if isinstance(name, str) else ""), (
            category if isinstance(category, str) else None
        )
    return "", None


class MealEditFields(BaseModel):
    """The editable surface of a meal.

    Allowlists exactly the five content fields, so the server-owned approval fields and
    id can never be set from an edit body (anti-mass-assignment). The list and length
    caps truncate rather than reject, so a value past a cap is normalized down instead
    of 422'd; blank name/description and an empty ingredient list still fail.

    ``confirm_flagged`` is a request-only override read by the gate, never persisted: it
    lets the admin resubmit past a flagged-ingredient warning. It cannot clear an
    unverifiable reading.
    """

    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    ingredients: list[ProposedIngredient] = Field(min_length=1)
    recipe: list[str] | None = None
    tags: list[str] = Field(default_factory=list)
    confirm_flagged: bool = False

    @field_validator("name", mode="before")
    @classmethod
    def _normalize_name(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return normalize_dish_text(value, max_chars=MAX_DISH_CHARS)

    @field_validator("description", mode="before")
    @classmethod
    def _normalize_description(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return normalize_dish_text(value, max_chars=MAX_DESCRIPTION_CHARS)

    @field_validator("ingredients", mode="before")
    @classmethod
    def _normalize_ingredients(cls, value: object) -> object:
        if not isinstance(value, list):
            return value
        return normalize_ingredients(_ingredient_pair(item) for item in value)

    @field_validator("recipe", mode="before")
    @classmethod
    def _normalize_recipe(cls, value: object) -> object:
        if not isinstance(value, list):
            return value
        return normalize_recipe(step for step in value if isinstance(step, str))

    @field_validator("tags", mode="before")
    @classmethod
    def _normalize_tags(cls, value: object) -> object:
        if not isinstance(value, list):
            return value
        return normalize_tags(tag for tag in value if isinstance(tag, str))


class AdminMealCreate(MealEditFields):
    """A new meal an admin writes by hand.

    Adds the one field a creation needs that an edit cannot change, the slot the meal
    belongs to, to the shared editable surface.
    """

    meal_type: MealType


class AdminMealUpdate(MealEditFields):
    """An admin's edit to a pending curated meal."""
