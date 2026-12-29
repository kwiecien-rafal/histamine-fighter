"""Tests for per-user saved meals: gates, snapshots, dedupe, cap, edits, and recipes.

These run against the test database. The save gates mirror the public pages: only
approved curated meals and revealed daily suggestions can be copied, and every miss
raises the same error so ids cannot be probed.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.embeddings import EMBEDDING_DIM
from app.enums import ApprovalStatus, MealType, SafetyLevel, SaveSource
from app.llm.config import LLMRequestConfig
from app.llm.request import RequestLLM
from app.models import CuratedMeal, DailySuggestion, SavedMeal
from app.models.user import User
from app.schemas.meal import RecipeGeneration
from app.schemas.saved import (
    SaveByReference,
    SavedMealUpdate,
    SaveFromLookup,
    SaveRequest,
)
from app.schemas.usage import LLMUsage
from app.services.daily_service import DailyService
from app.services.meal_service import MealService
from app.services.saved_meal_service import (
    SavedMealNotFound,
    SavedMealService,
    SaveLimitReached,
)
from tests.fakes import FakeEmbedder

_ZERO_VECTOR = [0.0] * EMBEDDING_DIM


async def _add_meal(
    session: AsyncSession,
    *,
    approval_status: ApprovalStatus = ApprovalStatus.APPROVED,
) -> CuratedMeal:
    meal = CuratedMeal(
        name="Courgette ribbon salad",
        meal_type=MealType.LUNCH,
        description="raw courgette ribbons with olive oil and fresh herbs",
        ingredients=[{"name": "courgette", "category": "vegetable"}],
        recipe=["Peel into ribbons.", "Toss with oil and herbs."],
        tags=["fresh"],
        cautioned_ingredients=[{"name": "spinach", "note": "fresh only"}],
        model="fake/test",
        reasoning_trace=[{"kind": "verify", "text": "All ingredients cleared the index."}],
        approval_status=approval_status,
        embedding=_ZERO_VECTOR,
    )
    session.add(meal)
    await session.flush()
    return meal


async def _add_suggestion(
    session: AsyncSession,
    *,
    reveal_at: datetime,
    approval_status: ApprovalStatus = ApprovalStatus.APPROVED,
) -> DailySuggestion:
    row = DailySuggestion(
        suggestion_date=reveal_at.date(),
        meal_type=MealType.BREAKFAST,
        content={
            "name": "Oat porridge",
            "description": "oats with pear and maple",
            "ingredients": [{"name": "oats", "category": "grain"}],
            "recipe": ["Simmer the oats.", "Top with pear."],
            "tags": ["warm"],
            "unverified_ingredients": ["maple syrup"],
        },
        model="fake/test",
        reasoning_trace=[],
        reveal_at=reveal_at,
        approval_status=approval_status,
    )
    session.add(row)
    await session.flush()
    return row


def _lookup(dish: str = "Spaghetti", **overrides: object) -> SaveFromLookup:
    """A lookup save as the result page submits it."""
    return SaveFromLookup.model_validate(
        {
            "source": "lookup",
            "lookup_id": str(uuid4()),
            "dish": dish,
            "verdict": "depends",
            "description": "Fresh tomato swapped for courgette keeps it in range.",
            "ingredients": [{"name": "courgette", "category": "vegetable"}],
            "model": "fake/test",
            **overrides,
        }
    )


async def _save(session: AsyncSession, user: User, payload: SaveRequest) -> tuple[SavedMeal, bool]:
    """Save through the service, with the real source gates behind it."""
    return await SavedMealService(session).save(
        user.id,
        payload,
        meals=MealService(session, FakeEmbedder()),
        daily=DailyService(session),
    )


def _reference(source: SaveSource, source_id: UUID) -> SaveByReference:
    """A save that names a source row for the server to copy."""
    return SaveByReference.model_validate({"source": source, "source_id": source_id})


# --- saving curated meals ---------------------------------------------------------


async def test_save_approved_curated_meal_snapshots_it(
    session: AsyncSession, public_user: User
) -> None:
    meal = await _add_meal(session)

    row, created = await _save(session, public_user, _reference(SaveSource.CURATED, meal.id))

    assert created is True
    assert row.source is SaveSource.CURATED
    assert row.source_key == str(meal.id)
    assert row.name == meal.name
    assert row.ingredients == [{"name": "courgette", "category": "vegetable"}]
    assert row.recipe == meal.recipe
    assert row.cautioned_ingredients == [{"name": "spinach", "note": "fresh only"}]
    # Free-form source tags are dropped; the copy is seeded with its meal slot.
    assert row.tags == ["lunch"]
    assert row.verdict is None
    assert row.edited_at is None


async def test_duplicate_save_returns_the_existing_snapshot(
    session: AsyncSession, public_user: User
) -> None:
    meal = await _add_meal(session)
    payload = _reference(SaveSource.CURATED, meal.id)

    first, first_created = await _save(session, public_user, payload)
    second, second_created = await _save(session, public_user, payload)

    assert (first_created, second_created) == (True, False)
    assert second.id == first.id
    assert len((await session.execute(select(SavedMeal))).scalars().all()) == 1


async def test_save_unapproved_curated_meal_reads_as_missing(
    session: AsyncSession, public_user: User
) -> None:
    meal = await _add_meal(session, approval_status=ApprovalStatus.PENDING)

    with pytest.raises(SavedMealNotFound):
        await _save(session, public_user, _reference(SaveSource.CURATED, meal.id))


# --- saving daily suggestions -----------------------------------------------------


async def test_save_revealed_daily_suggestion_snapshots_public_content(
    session: AsyncSession, public_user: User
) -> None:
    suggestion = await _add_suggestion(session, reveal_at=datetime.now(UTC) - timedelta(hours=2))

    row, _ = await _save(session, public_user, _reference(SaveSource.DAILY, suggestion.id))

    assert row.name == "Oat porridge"
    assert row.meal_type is MealType.BREAKFAST
    assert row.tags == ["breakfast"]
    # The review-only field never reaches the user's copy.
    assert row.ingredients == [{"name": "oats", "category": "grain"}]


@pytest.mark.parametrize(
    ("reveal_in", "approval_status"),
    [
        (timedelta(hours=2), ApprovalStatus.APPROVED),
        (timedelta(hours=-2), ApprovalStatus.PENDING),
    ],
)
async def test_save_unpublished_daily_suggestion_reads_as_missing(
    session: AsyncSession,
    public_user: User,
    reveal_in: timedelta,
    approval_status: ApprovalStatus,
) -> None:
    suggestion = await _add_suggestion(
        session, reveal_at=datetime.now(UTC) + reveal_in, approval_status=approval_status
    )

    with pytest.raises(SavedMealNotFound):
        await _save(session, public_user, _reference(SaveSource.DAILY, suggestion.id))


# --- saving lookup results --------------------------------------------------------


async def test_save_lookup_result_keys_on_the_client_minted_id(
    session: AsyncSession, public_user: User
) -> None:
    payload = _lookup("  Spaghetti  ")

    row, _ = await _save(session, public_user, payload)

    assert row.source_key == str(payload.lookup_id)
    assert row.name == "Spaghetti"
    assert row.verdict is SafetyLevel.DEPENDS
    assert row.meal_type is None
    assert row.recipe is None
    assert row.tags == ["dish_check"]


async def test_resave_of_the_same_result_returns_the_existing_snapshot(
    session: AsyncSession, public_user: User
) -> None:
    payload = _lookup()

    first, _ = await _save(session, public_user, payload)
    second, created = await _save(session, public_user, payload)

    assert created is False
    assert second.id == first.id


async def test_same_named_results_save_separately_with_suffixed_names(
    session: AsyncSession, public_user: User
) -> None:
    # The suffix comparison is casefolded, so a shouted duplicate collides too.
    names = [
        (await _save(session, public_user, _lookup(dish)))[0].name
        for dish in ("Spaghetti", "Spaghetti", "SPAGHETTI (1)")
    ]

    assert names == ["Spaghetti", "Spaghetti (1)", "SPAGHETTI (1) (1)"]


async def test_lookup_save_carries_a_generated_recipe(
    session: AsyncSession, public_user: User
) -> None:
    payload = _lookup(
        recipe=["Boil the pasta.", "   ", "Toss and serve."], recipe_model="recipe/model"
    )

    row, _ = await _save(session, public_user, payload)

    assert row.recipe == ["Boil the pasta.", "Toss and serve."]
    assert row.recipe_model == "recipe/model"


def test_lookup_save_drops_a_recipe_model_without_steps() -> None:
    payload = _lookup(recipe=["   "], recipe_model="recipe/model")

    assert payload.recipe is None
    assert payload.recipe_model is None


def test_lookup_save_truncates_oversized_text() -> None:
    assert len(_lookup(description="x" * 5000).description) == 1000


@pytest.mark.parametrize(
    "overrides", [{"lookup_id": "not-a-uuid"}, {"ingredients": [{"name": "   "}]}]
)
def test_an_unusable_lookup_save_is_refused(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _lookup(**overrides)


async def test_save_cap_refuses_a_new_save_but_not_a_held_one(
    session: AsyncSession, public_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "saved_meals_cap", 1)
    held = _lookup("First dish")
    await _save(session, public_user, held)

    with pytest.raises(SaveLimitReached):
        await _save(session, public_user, _lookup("Second dish"))

    _, created = await _save(session, public_user, held)
    assert created is False


# --- editing ----------------------------------------------------------------------


def _update(tags: list[str]) -> SavedMealUpdate:
    """An edit to a saved copy carrying the given tags."""
    return SavedMealUpdate.model_validate(
        {
            "name": "My courgette salad",
            "description": "with extra herbs",
            "ingredients": [{"name": "courgette", "category": "vegetable"}],
            "recipe": ["Peel.", "Toss."],
            "tags": tags,
        }
    )


async def test_edit_marks_the_copy_user_modified(session: AsyncSession, public_user: User) -> None:
    meal = await _add_meal(session)
    row, _ = await _save(session, public_user, _reference(SaveSource.CURATED, meal.id))

    await SavedMealService(session).update(row, _update(["Lunch", "green", "lunch"]))

    assert row.name == "My courgette salad"
    # Vocabulary tags are casefolded and deduped, order preserved.
    assert row.tags == ["lunch", "green"]
    assert row.edited_at is not None
    # The source meal is untouched; only the user's copy changed.
    assert meal.name == "Courgette ribbon salad"


def test_edit_keeps_tags_beyond_the_composer_cap() -> None:
    # Nine vocabulary tags: past the composer's 8-tag cap, which would have silently
    # dropped the last one. The closed vocabulary bounds the count instead.
    tags = ["breakfast", "lunch", "dinner", "snack", "dish_check", "pink", "red", "green", "blue"]

    assert _update(tags).tags == tags


# --- generating a recipe for a saved meal ------------------------------------------


class _StubRecipeAgent:
    """Stands in for RecipeAgent; fails the test if called when it must not be."""

    def __init__(self, steps: list[str] | None = None) -> None:
        self._steps = steps

    async def run(self, **kwargs: object) -> RecipeGeneration:
        assert self._steps is not None, "the recipe agent must not be called here"
        return RecipeGeneration(steps=self._steps, model="recipe/model", usage=LLMUsage())


def _resolved() -> RequestLLM:
    """A resolved config with nothing to charge."""
    return RequestLLM(config=LLMRequestConfig())


async def test_generate_recipe_persists_the_steps(session: AsyncSession, public_user: User) -> None:
    steps = ["Peel the courgette.", "Toss with oil."]
    row, _ = await _save(session, public_user, _lookup())

    response = await SavedMealService(session).generate_recipe(
        public_user.id,
        row.id,
        agent=_StubRecipeAgent(steps),  # type: ignore[arg-type]
        resolved=_resolved(),
    )

    assert response.meal.recipe == steps
    assert response.recipe_model == "recipe/model"
    # Generated content is not a user edit: the verified badge must survive.
    assert response.meal.edited_at is None
    assert row.recipe == steps
    assert row.recipe_model == "recipe/model"


async def test_generate_recipe_returns_existing_without_a_model_call(
    session: AsyncSession, public_user: User
) -> None:
    meal = await _add_meal(session)
    row, _ = await _save(session, public_user, _reference(SaveSource.CURATED, meal.id))

    response = await SavedMealService(session).generate_recipe(
        public_user.id,
        row.id,
        agent=_StubRecipeAgent(None),  # type: ignore[arg-type]
        resolved=_resolved(),
    )

    assert response.meal.recipe == meal.recipe
    assert response.usage.calls == 0
    # A snapshot recipe has no recipe_model; the save's producer is the
    # closest honest provenance.
    assert response.recipe_model == row.model


async def test_generate_recipe_for_unknown_save_reads_as_missing(
    session: AsyncSession, public_user: User
) -> None:
    with pytest.raises(SavedMealNotFound):
        await SavedMealService(session).generate_recipe(
            public_user.id,
            uuid4(),
            agent=_StubRecipeAgent(None),  # type: ignore[arg-type]
            resolved=_resolved(),
        )


async def test_generate_recipe_after_concurrent_delete_reads_as_missing(
    session: AsyncSession, public_user: User
) -> None:
    # The save vanishes while the model writes (second tab deleted it): nothing
    # persists, and the response must not pretend a recipe exists.
    row, _ = await _save(session, public_user, _lookup())

    class _DeletingAgent(_StubRecipeAgent):
        async def run(self, **kwargs: object) -> RecipeGeneration:
            await session.delete(row)
            await session.flush()
            return await super().run(**kwargs)

    with pytest.raises(SavedMealNotFound):
        await SavedMealService(session).generate_recipe(
            public_user.id,
            row.id,
            agent=_DeletingAgent(["Serve."]),  # type: ignore[arg-type]
            resolved=_resolved(),
        )
