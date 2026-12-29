"""Tests for the dish-lookup orchestration: caching and the cache-write gate.

The agent and the cache are both stubbed, so no database and no LLM: what is asserted
is the order of the steps, which is a cost contract.
"""

import pytest

from app.config import settings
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
    DishAssessmentRequest,
    DishAssessmentResponse,
    DishLookupRequest,
    DishRewriteRequest,
    IngredientAssessment,
    IngredientChange,
    IngredientProposalResponse,
    LookupRecipeRequest,
    ProposedIngredient,
    RecipeGeneration,
)
from app.schemas.usage import LLMUsage
from app.services.dish_lookup_service import DishLookupService


class _StubAgent:
    """Stands in for DishLookupAgent, echoing inputs back in canned responses."""

    async def propose(self, dish: str) -> IngredientProposalResponse:
        return IngredientProposalResponse(
            dish=dish,
            ingredients=[
                ProposedIngredient(name="tomato", category="vegetable"),
                ProposedIngredient(name="parmesan", category="aged hard cheese"),
            ],
            model="stub/model",
            usage=LLMUsage(),
        )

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

        return DishAssessmentResponse(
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

    async def adapt(
        self,
        dish: str,
        ingredients: list[ConfirmedIngredient],
        assessment: DishAssessmentResponse,
    ) -> AdaptedDish:
        return AdaptedDish(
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


class _MissLookupCache:
    """A transparent cache: every read misses, every write is dropped.

    Keeps these tests database-free; the real cache behaviour is covered in
    test_lookup_cache_service.
    """

    async def get_proposal(self, dish: str) -> None:
        return None

    async def store_proposal(self, response: object) -> None:
        return None

    async def get_assessment(self, dish: str, ingredients: object) -> None:
        return None

    async def store_assessment(self, dish: str, ingredients: object, response: object) -> None:
        return None

    async def get_rewrite(self, dish: str, ingredients: object) -> None:
        return None

    async def store_rewrite(self, dish: str, ingredients: object, response: object) -> None:
        return None


class _RecordingCache(_MissLookupCache):
    """A miss cache that remembers which store methods the service invoked."""

    def __init__(self) -> None:
        self.stored: list[str] = []

    async def store_proposal(self, response: object) -> None:
        self.stored.append("proposal")

    async def store_assessment(self, dish: str, ingredients: object, response: object) -> None:
        self.stored.append("assessment")

    async def store_rewrite(self, dish: str, ingredients: object, response: object) -> None:
        self.stored.append("rewrite")


def _service(cache: _MissLookupCache | None = None) -> DishLookupService:
    """The service over a stub cache, which misses everything by default."""
    return DishLookupService(cache or _MissLookupCache())  # type: ignore[arg-type]


PASTA = [ConfirmedIngredient(name="tomato")]


def _assessment_hit() -> DishAssessmentResponse:
    """An assessment an earlier request left in the cache."""
    return DishAssessmentResponse(
        dish="pasta",
        verdict=SafetyLevel.AVOID,
        explanation="Tomato is recorded as incompatible.",
        adaptations=[],
        advisories=[],
        integrity=DishIntegrity.PRESERVED,
        ingredients=[IngredientAssessment(name="tomato", safety=SafetyLevel.AVOID, found=True)],
        model="earlier/model",
        cached=True,
        usage=LLMUsage(),
    )


async def test_propose_serves_a_cache_hit() -> None:
    hit = IngredientProposalResponse(
        dish="pasta",
        ingredients=[ProposedIngredient(name="beef", category="fresh meat")],
        model="earlier/model",
        cached=True,
        usage=LLMUsage(),
    )

    class _HitCache(_MissLookupCache):
        async def get_proposal(self, dish: str) -> IngredientProposalResponse:  # type: ignore[override]
            return hit

    response = await _service(_HitCache()).propose(
        DishLookupRequest(dish="pasta"),
        agent=_StubAgent(),  # type: ignore[arg-type]
    )

    assert response is hit


async def test_assess_serves_a_cache_hit() -> None:
    hit = _assessment_hit()

    class _HitCache(_MissLookupCache):
        async def get_assessment(  # type: ignore[override]
            self, dish: str, ingredients: object
        ) -> DishAssessmentResponse:
            return hit

    response = await _service(_HitCache()).assess(
        DishAssessmentRequest(dish="pasta", ingredients=PASTA),
        agent=_StubAgent(),  # type: ignore[arg-type]
    )

    assert response is hit


@pytest.mark.parametrize(
    ("public", "trusted"),
    [
        (True, False),  # BYO must not write shared state on a public deployment
        (False, True),  # self-hosted: one trust domain
    ],
)
async def test_cache_writes_are_gated_to_trusted_models(
    monkeypatch: pytest.MonkeyPatch, public: bool, trusted: bool
) -> None:
    # The gate matters most for the rewrite: a cached one is a dish every later
    # visitor is told to cook.
    monkeypatch.setattr(settings, "public_deployment", public)
    cache = _RecordingCache()
    service = _service(cache)
    agent = _StubAgent()

    await service.propose(
        DishLookupRequest(dish="pasta"),
        agent=agent,  # type: ignore[arg-type]
    )
    await service.adapt(
        DishRewriteRequest(dish="pasta", ingredients=PASTA),
        agent=agent,  # type: ignore[arg-type]
    )

    assert cache.stored == (["proposal", "assessment", "rewrite"] if trusted else [])


async def test_a_cached_assessment_still_gets_a_fresh_rewrite() -> None:
    class _AssessmentOnlyCache(_MissLookupCache):
        async def get_assessment(  # type: ignore[override]
            self, dish: str, ingredients: object
        ) -> DishAssessmentResponse:
            return _assessment_hit()

    assessment, adapted = await _service(_AssessmentOnlyCache()).adapt(
        DishRewriteRequest(dish="pasta", ingredients=PASTA),
        agent=_StubAgent(),  # type: ignore[arg-type]
    )

    assert assessment.model == "earlier/model"
    assert adapted.name == "Courgette Pasta"


async def test_a_cached_rewrite_still_runs_its_missing_assessment() -> None:
    hit = AdaptedDish(
        dish="pasta",
        name="Courgette Pasta",
        outcome=RewriteOutcome.ADAPTED,
        explanation="From an earlier run.",
        ingredients=[ProposedIngredient(name="courgette")],
        verdict=SafetyLevel.SAFE,
        model="earlier/model",
        cached=True,
        usage=LLMUsage(),
    )

    class _RewriteOnlyCache(_MissLookupCache):
        async def get_rewrite(  # type: ignore[override]
            self, dish: str, ingredients: object
        ) -> AdaptedDish:
            return hit

    assessment, adapted = await _service(_RewriteOnlyCache()).adapt(
        DishRewriteRequest(dish="pasta", ingredients=PASTA),
        agent=_StubAgent(),  # type: ignore[arg-type]
    )

    assert adapted is hit
    assert assessment.model == "stub/model"


async def test_alternatives_answer_the_goal_asked_for() -> None:
    response = await _service().alternatives(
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

    response = await _service().recipe(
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
