"""Tests for the dish-lookup orchestration.

The agents are stubbed, so no database and no LLM: what is asserted is the order of the
steps and what each one is handed.
"""

from app.enums import (
    AdaptationAction,
    AlternativeGoal,
    CulinaryRole,
    DishIntegrity,
    HistamineMechanism,
    RewriteOutcome,
    SafetyLevel,
)
from app.schemas.meal import (
    Adaptation,
    AdaptedDish,
    Advisory,
    CautionedIngredient,
    ConfirmedIngredient,
    DishAlternative,
    DishAlternativesRequest,
    DishAlternativesResponse,
    DishAssessmentResponse,
    DishRewriteRequest,
    IngredientAssessment,
    IngredientChange,
    LookupRecipeRequest,
    ProposedIngredient,
    RecipeGeneration,
)
from app.schemas.usage import LLMUsage
from app.services.dish_lookup_service import DishLookupService


class _StubAgent:
    """Stands in for DishLookupAgent, echoing inputs back in canned responses."""

    def __init__(self) -> None:
        self.assessment: DishAssessmentResponse | None = None
        self.adapted_from: DishAssessmentResponse | None = None
        self.adapted: AdaptedDish | None = None

    async def assess(
        self, dish: str, ingredients: list[ConfirmedIngredient]
    ) -> DishAssessmentResponse:
        def _reading(item: ConfirmedIngredient) -> IngredientAssessment:
            if item.name == "tomato":
                return IngredientAssessment(
                    name=item.name,
                    safety=SafetyLevel.AVOID,
                    found=True,
                    matched_on="ingredient",
                    mechanisms=[HistamineMechanism.HIGH_HISTAMINE],
                )
            return IngredientAssessment(name=item.name, safety=SafetyLevel.SAFE, found=False)

        self.assessment = DishAssessmentResponse(
            dish=dish,
            explanation="Tomato is recorded as incompatible.",
            adaptations=[
                Adaptation(
                    ingredients=["tomato"],
                    role=CulinaryRole.CORE,
                    action=AdaptationAction.NO_SAFE_SWAP,
                    swap=None,
                    reason="Nothing keeps this dish intact.",
                )
            ],
            advisories=[Advisory(ingredient="onion", note="Tolerated by most when cooked.")],
            integrity=DishIntegrity.LOST,
            verdict=SafetyLevel.AVOID,
            ingredients=[_reading(item) for item in ingredients],
            model="stub/model",
            usage=LLMUsage(),
        )
        return self.assessment

    async def adapt(
        self,
        dish: str,
        ingredients: list[ConfirmedIngredient],
        assessment: DishAssessmentResponse,
    ) -> AdaptedDish:
        self.adapted_from = assessment
        self.adapted = AdaptedDish(
            dish=assessment.dish,
            name="Courgette Pasta",
            outcome=RewriteOutcome.ADAPTED,
            explanation="Courgette carries the sauce.",
            ingredients=[ProposedIngredient(name="courgette", category="vegetable")],
            changes=[
                IngredientChange(
                    original="tomato", replacement="courgette", reason="Same body, no histamine."
                )
            ],
            verdict=SafetyLevel.SAFE,
            model="stub/model",
            usage=LLMUsage(),
        )
        return self.adapted

    async def alternatives(
        self,
        dish: str,
        goal: AlternativeGoal,
        avoid_ingredients: list[str],
        prefer_ingredients: list[str] | None = None,
    ) -> DishAlternativesResponse:
        return DishAlternativesResponse(
            dish=dish,
            goal=goal,
            alternatives=[DishAlternative(name="Courgette Pasta", pitch="Fresh and herby.")],
            model="stub/model",
            usage=LLMUsage(),
        )


PASTA = [ConfirmedIngredient(name="tomato")]


async def test_adapt_rewrites_from_the_assessment_it_returns() -> None:
    agent = _StubAgent()

    assessment, adapted = await DishLookupService().adapt(
        DishRewriteRequest(dish="pasta", ingredients=PASTA),
        agent=agent,  # type: ignore[arg-type]
    )

    assert assessment is agent.assessment
    assert agent.adapted_from is assessment
    assert adapted is agent.adapted


async def test_alternatives_answer_the_goal_asked_for() -> None:
    response = await DishLookupService().alternatives(
        DishAlternativesRequest(
            dish="pasta", goal=AlternativeGoal.SAME_STYLE, avoid_ingredients=["tomato"]
        ),
        agent=_StubAgent(),  # type: ignore[arg-type]
    )

    assert response.goal is AlternativeGoal.SAME_STYLE


class _StubRecipeAgent:
    """Stands in for RecipeAgent, capturing what the service hands it."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def run(
        self,
        name: str,
        description: str,
        ingredients: list[ProposedIngredient],
        cautions: list[CautionedIngredient],
    ) -> RecipeGeneration:
        self.calls.append(
            {
                "name": name,
                "description": description,
                "ingredients": ingredients,
                "cautions": cautions,
            }
        )
        return RecipeGeneration(steps=["Chop.", "Simmer."], model="stub/model", usage=LLMUsage())


async def test_a_recipe_carries_the_advisories() -> None:
    agent = _StubRecipeAgent()

    response = await DishLookupService().recipe(
        LookupRecipeRequest(
            dish="courgette pasta",
            description="Light and herby.",
            ingredients=[ConfirmedIngredient(name="courgette")],
            advisories=[Advisory(ingredient="spinach", note="fresh only")],
        ),
        agent=agent,  # type: ignore[arg-type]
    )

    assert response.steps == ["Chop.", "Simmer."]
    # The assessment's advisories reach the agent as its cautioned ingredients.
    assert agent.calls[0]["name"] == "courgette pasta"
    assert agent.calls[0]["cautions"] == [CautionedIngredient(name="spinach", note="fresh only")]
