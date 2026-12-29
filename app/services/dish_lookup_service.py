"""Orchestration for the dish-lookup steps.

The order of each step is a cost contract, not an implementation detail: the cache is
read before the model is called, and a write-back is gated on the deployment, since a
public visitor brings a model of their own. Holding that here rather than in a route
keeps the pages free of any of it.
"""

from app.agents.dish_lookup import DishLookupAgent
from app.agents.recipe import RecipeAgent
from app.config import settings
from app.schemas.meal import (
    AdaptedDish,
    CautionedIngredient,
    DishAlternativesRequest,
    DishAlternativesResponse,
    DishAssessmentRequest,
    DishAssessmentResponse,
    DishLookupRequest,
    DishRewriteRequest,
    IngredientProposalResponse,
    LookupRecipeRequest,
    ProposedIngredient,
    RecipeGeneration,
)
from app.services.lookup_cache_service import LookupCacheService


def _cache_writes_allowed() -> bool:
    """Whether this request's output may enter the shared lookup cache."""
    return not settings.public_deployment


class DishLookupService:
    """The dish-lookup flow: propose, assess, adapt, recipe, alternatives."""

    def __init__(self, cache: LookupCacheService) -> None:
        self._cache = cache

    async def propose(
        self,
        payload: DishLookupRequest,
        *,
        agent: DishLookupAgent,
    ) -> IngredientProposalResponse:
        """Ask the model what is in the dish, serving a cached proposal when there is one."""
        cached = await self._cache.get_proposal(payload.dish)
        if cached is not None:
            return cached
        response = await agent.propose(dish=payload.dish)
        if _cache_writes_allowed():
            await self._cache.store_proposal(response)
        return response

    async def assess(
        self,
        payload: DishAssessmentRequest,
        *,
        agent: DishLookupAgent,
    ) -> DishAssessmentResponse:
        """Grade the confirmed ingredient list, serving a still-valid cached verdict first."""
        # A hit is only served while its grounding fingerprint still matches the
        # live index — no model call either way; see the service.
        cached = await self._cache.get_assessment(payload.dish, payload.ingredients)
        if cached is not None:
            return cached
        response = await agent.assess(dish=payload.dish, ingredients=payload.ingredients)
        if _cache_writes_allowed():
            await self._cache.store_assessment(payload.dish, payload.ingredients, response)
        return response

    async def adapt(
        self,
        payload: DishRewriteRequest,
        *,
        agent: DishLookupAgent,
    ) -> tuple[DishAssessmentResponse, AdaptedDish]:
        """Assess the dish, then rewrite it into a version the index supports."""
        cached = await self._cache.get_rewrite(payload.dish, payload.ingredients)
        assessment = await self.assess(
            DishAssessmentRequest(dish=payload.dish, ingredients=payload.ingredients),
            agent=agent,
        )
        if cached is not None:
            return assessment, cached
        adapted = await agent.adapt(payload.dish, payload.ingredients, assessment)
        if _cache_writes_allowed():
            await self._cache.store_rewrite(payload.dish, payload.ingredients, adapted)
        return assessment, adapted

    async def recipe(
        self,
        payload: LookupRecipeRequest,
        *,
        agent: RecipeAgent,
    ) -> RecipeGeneration:
        """Write a recipe for an assessed dish, persisting nothing."""
        return await agent.run(
            name=payload.dish,
            description=payload.description,
            ingredients=[
                ProposedIngredient(name=item.name, category=item.category)
                for item in payload.ingredients
            ],
            cautions=[
                CautionedIngredient(name=item.ingredient, note=item.note)
                for item in payload.advisories
            ],
        )

    async def alternatives(
        self,
        payload: DishAlternativesRequest,
        *,
        agent: DishLookupAgent,
    ) -> DishAlternativesResponse:
        """Suggest other dishes for a goal when the assessed one cannot be rescued."""
        # Both ingredient lists are client-asserted: they only steer the suggestion
        # prompt, and every picked suggestion is fully re-vetted via propose/assess.
        return await agent.alternatives(
            dish=payload.dish,
            goal=payload.goal,
            avoid_ingredients=payload.avoid_ingredients,
            prefer_ingredients=payload.prefer_ingredients,
        )
