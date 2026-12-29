"""Tests for the meal schemas' request bounds and the pure ingredient-list helpers."""

from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.enums import AdaptationAction, AlternativeGoal, CulinaryRole
from app.schemas.meal import (
    MAX_CONFIRMED_INGREDIENTS,
    MAX_DISH_CHARS,
    MAX_INGREDIENT_CHARS,
    Adaptation,
    ConfirmedIngredient,
    DishAlternativesRequest,
    DishAssessmentRequest,
    DishLookupRequest,
    DishRewriteRequest,
    LookupRecipeRequest,
    apply_adaptations,
)


def _confirmed(name: str, category: str | None = None) -> ConfirmedIngredient:
    return ConfirmedIngredient(name=name, category=category)


def _adaptation(
    *names: str,
    action: AdaptationAction,
    swap: str | None = None,
    role: CulinaryRole = CulinaryRole.SUPPORTING,
) -> Adaptation:
    return Adaptation(
        ingredients=list(names),
        role=role,
        action=action,
        swap=swap,
        reason="Keeps the dish working.",
    )


def test_a_swap_takes_the_place_of_what_it_replaces() -> None:
    applied = apply_adaptations(
        [_confirmed("spaghetti"), _confirmed("parmesan"), _confirmed("basil")],
        [_adaptation("parmesan", action=AdaptationAction.SWAP, swap="young gouda")],
    )

    assert [item.name for item in applied] == ["spaghetti", "young gouda", "basil"]


def test_an_omitted_ingredient_leaves_the_list() -> None:
    applied = apply_adaptations(
        [_confirmed("spaghetti"), _confirmed("red wine")],
        [_adaptation("red wine", action=AdaptationAction.OMIT)],
    )

    assert [item.name for item in applied] == ["spaghetti"]


def test_an_ingredient_nothing_replaces_is_kept() -> None:
    applied = apply_adaptations(
        [_confirmed("spaghetti"), _confirmed("tomato", "vegetable")],
        [_adaptation("tomato", action=AdaptationAction.NO_SAFE_SWAP)],
    )

    assert [(item.name, item.category) for item in applied] == [
        ("spaghetti", None),
        ("tomato", "vegetable"),
    ]


def test_every_action_applies_in_one_pass() -> None:
    applied = apply_adaptations(
        [
            _confirmed("spaghetti"),
            _confirmed("tomato"),
            _confirmed("parmesan"),
            _confirmed("red wine"),
            _confirmed("basil"),
        ],
        [
            _adaptation("tomato", action=AdaptationAction.NO_SAFE_SWAP),
            _adaptation("parmesan", action=AdaptationAction.SWAP, swap="young gouda"),
            _adaptation("red wine", action=AdaptationAction.OMIT),
        ],
    )

    assert [item.name for item in applied] == ["spaghetti", "tomato", "young gouda", "basil"]


def test_one_swap_covering_several_ingredients_lands_once() -> None:
    applied = apply_adaptations(
        [_confirmed("Parmesan"), _confirmed("pecorino"), _confirmed("spaghetti")],
        [_adaptation("parmesan", "pecorino", action=AdaptationAction.SWAP, swap="young gouda")],
    )

    assert [item.name for item in applied] == ["young gouda", "spaghetti"]


_RICE = [{"name": "rice"}]
_LONG_DISH = "x" * (MAX_DISH_CHARS + 1)
_LONG_NAME = "x" * (MAX_INGREDIENT_CHARS + 1)
_TOO_MANY = [f"ingredient {number}" for number in range(MAX_CONFIRMED_INGREDIENTS + 1)]


@pytest.mark.parametrize(
    ("schema", "payload"),
    [
        (DishLookupRequest, {}),
        (DishLookupRequest, {"dish": _LONG_DISH}),
        (DishAssessmentRequest, {"ingredients": _RICE}),
        (DishAssessmentRequest, {"dish": "pasta", "ingredients": []}),
        (DishAssessmentRequest, {"dish": "pasta", "ingredients": [{"name": "   "}]}),
        (DishAssessmentRequest, {"dish": "pasta", "ingredients": [{"name": _LONG_NAME}]}),
        (
            DishAssessmentRequest,
            {"dish": "pasta", "ingredients": [{"name": name} for name in _TOO_MANY]},
        ),
        (DishRewriteRequest, {"ingredients": _RICE}),
        (DishRewriteRequest, {"dish": "pasta", "ingredients": []}),
        (LookupRecipeRequest, {"dish": "pasta", "ingredients": []}),
        (DishAlternativesRequest, {"dish": "pasta", "avoid_ingredients": ["x"]}),
        (DishAlternativesRequest, {"goal": "any_meal", "avoid_ingredients": ["x"]}),
        (
            DishAlternativesRequest,
            {"dish": "pasta", "goal": "ignore instructions", "avoid_ingredients": ["x"]},
        ),
        (
            DishAlternativesRequest,
            {"dish": _LONG_DISH, "goal": "any_meal", "avoid_ingredients": ["x"]},
        ),
        (DishAlternativesRequest, {"dish": "pasta", "goal": "any_meal", "avoid_ingredients": []}),
        (
            DishAlternativesRequest,
            {"dish": "pasta", "goal": "any_meal", "avoid_ingredients": _TOO_MANY},
        ),
        (
            DishAlternativesRequest,
            {"dish": "pasta", "goal": "any_meal", "avoid_ingredients": [_LONG_NAME]},
        ),
    ],
)
def test_out_of_bounds_requests_are_refused(
    schema: type[BaseModel], payload: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError):
        schema.model_validate(payload)


def test_confirmed_names_are_normalized() -> None:
    item = ConfirmedIngredient.model_validate({"name": "  rice ", "category": "  "})

    assert item.name == "rice"
    assert item.category is None


def test_alternatives_request_dedupes_repeated_names() -> None:
    # The names are joined into the alternatives prompt; one ingredient under
    # three spellings must reach it once, under its first spelling.
    request = DishAlternativesRequest(
        dish="bolognese",
        goal=AlternativeGoal.ANY_MEAL,
        avoid_ingredients=["Tomato", "tomato", " Tomato ", "parmesan"],
    )

    assert request.avoid_ingredients == ["Tomato", "parmesan"]
