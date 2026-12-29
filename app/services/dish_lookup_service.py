"""Orchestration for the dish-lookup steps.

A rewrite always follows an assessment made in the same call, never one a caller
supplies. Holding that order here rather than in a route keeps the pages free of it.
"""

from app.agents.dish_lookup import DishLookupAgent
from app.agents.recipe import RecipeAgent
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


class DishLookupService:
    """The dish-lookup flow: propose, assess, adapt, recipe, alternatives."""

    async def propose(
        self,
        payload: DishLookupRequest,
        *,
        agent: DishLookupAgent,
    ) -> IngredientProposalResponse:
        """Ask the model what is in the dish."""
        return await agent.propose(dish=payload.dish)

    async def assess(
        self,
        payload: DishAssessmentRequest,
        *,
        agent: DishLookupAgent,
    ) -> DishAssessmentResponse:
        """Grade the confirmed ingredient list."""
        return await agent.assess(dish=payload.dish, ingredients=payload.ingredients)

    async def adapt(
        self,
        payload: DishRewriteRequest,
        *,
        agent: DishLookupAgent,
    ) -> tuple[DishAssessmentResponse, AdaptedDish]:
        """Assess the dish, then rewrite it into a version the index supports."""
        assessment = await self.assess(
            DishAssessmentRequest(dish=payload.dish, ingredients=payload.ingredients),
            agent=agent,
        )
        adapted = await agent.adapt(payload.dish, payload.ingredients, assessment)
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
