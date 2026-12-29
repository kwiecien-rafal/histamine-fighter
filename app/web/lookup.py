"""The dish lookup: the flagship human-in-the-loop flow, as ordinary pages.

Two ways in, one thing they answer. The visitor either names a dish and lets the
model work out what usually goes into it, or lists the ingredients themselves;
from there both run the same assessment and rewrite and land on the same page — a
version of the dish with nothing avoid-level in it, or why there is none. That is
why the two entries are one flow rather than two: a dish this app puts its name to
is never one the index would refuse. The editor comes after the answer, not in
front of it, so the person still has the last word without waiting for a list they
did not ask to review.

The lookup caches live in ``DishLookupService``; these routes turn a form into that
call and its refusal into page copy.

Nothing is kept server-side between steps. Everything a result page can still do —
write a recipe, fetch alternatives — needs the assessment it came from, so the page
carries it back in one hidden field that is re-validated here. That gives nothing
away: the recipe and alternatives payloads are client-asserted by contract already,
and both the verdict and the rewritten list were computed in code from the curated
index before they were ever rendered.

The LLM provider is resolved inside the handlers rather than through ``Depends``:
a visitor whose provider has no key has to read an explanation on the page, not a
bare 400 JSON body.
"""

from typing import NamedTuple

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, ValidationError
from slowapi.errors import RateLimitExceeded

from app.agents.dish_lookup import DishLookupAgent
from app.dependencies import (
    build_dish_lookup_agent,
    build_recipe_agent,
    get_dish_lookup_service,
    get_ingredient_service,
    get_meal_service,
)
from app.enums import AlternativeGoal, RewriteOutcome, SafetyLevel
from app.llm.config import LLMRequestConfig
from app.llm.errors import LLMError, LLMInvocationError, LLMRejectedError
from app.schemas.meal import (
    MAX_DISH_CHARS,
    AdaptedDish,
    Advisory,
    ConfirmedIngredient,
    DishAlternativesRequest,
    DishAlternativesResponse,
    DishAssessmentResponse,
    DishLookupRequest,
    DishRewriteRequest,
    LookupRecipeRequest,
    ProposedIngredient,
    RecipeGeneration,
    apply_adaptations,
)
from app.schemas.usage import LLMUsage
from app.services.dish_lookup_service import DishLookupService
from app.services.ingredient_service import IngredientService
from app.services.meal_service import MealService
from app.web.deps import (
    confirmed_ingredients,
    dish_chips,
    known_categories,
    read_known_categories,
    swap_rows,
    templates,
)

router = APIRouter(prefix="/lookup")

# The bar for a hand-typed list. With no proposal behind it there is no
# model-vetted context at all, so a single ingredient is not worth a model call.
MANUAL_MIN_INGREDIENTS = 2

# Which half of the entry form to read. Anything else means the model works the
# ingredients out, so a post carrying only a dish name — the alternatives list, an
# old tab — is the name path by default.
MODE_OWN = "own"

# Everything a step can fail with that the visitor should read as a sentence, which
# the app's exception handlers would otherwise turn into a JSON body.
_STEP_FAILURES = (RateLimitExceeded, LLMError)


class LookupState(BaseModel):
    """Everything a result page holds, round-tripped through one hidden field.

    ``alternatives`` keeps the suggestions already fetched for each goal, so going
    back to a goal costs no second model call.

    ``adapted`` is required, not optional: every way into this flow assesses and
    rewrites in one step, so the dish the page is *about* is always the rewritten
    one. The recipe and the ingredient list follow it through the
    properties below rather than each step deciding which dish it means. A state
    from before that — a tab held open across a deploy — fails validation here and
    is sent back to the start, which is what any unreadable state does.
    """

    result: DishAssessmentResponse
    # The list the verdict was computed from, categories included. Carried because
    # a re-check re-grounds it, and a category dropped here would miss the
    # assessment cache and pay for a second reading of the same dish.
    confirmed: list[ConfirmedIngredient]
    adapted: AdaptedDish
    recipe: RecipeGeneration | None = None
    alternatives: dict[AlternativeGoal, DishAlternativesResponse] = Field(default_factory=dict)

    @property
    def dish(self) -> str:
        """The dish this page is now about."""
        return self.adapted.name

    @property
    def description(self) -> str:
        return self.adapted.explanation

    @property
    def ingredients(self) -> list[ProposedIngredient]:
        """What is actually in the dish being shown."""
        return self.adapted.ingredients or apply_adaptations(
            self.confirmed, self.result.adaptations
        )

    @property
    def advisories(self) -> list[Advisory]:
        """The keep-an-eye-on notes for the dish on the page."""
        if self.adapted.outcome is not RewriteOutcome.ADAPTED:
            return self.result.advisories
        return [
            Advisory(ingredient=item.name, note=item.note)
            for item in self.adapted.cautioned_ingredients
        ]

    @property
    def model(self) -> str:
        """Which model produced what is shown; the assessment's when none rewrote it."""
        return self.adapted.model or self.result.model


class ModelCall(NamedTuple):
    """One page's model provenance and token cost, for the browser's usage tally.

    Rendered into the page the calls produced; the script adds it to the running
    total kept in the visitor's own browser. A page whose every step came from the
    cache made no call, so it is reported as none at all rather than as a call that
    cost nothing.
    """

    step: str
    model: str
    usage: LLMUsage


@router.get("", response_class=HTMLResponse, name="web.lookup")
async def entry(
    request: Request,
    dish: str = Query(default="", description="A dish name to start from."),
    mode: str = Query(default="", description="Open on the ingredient editor when 'own'."),
) -> HTMLResponse:
    """Name a dish, or list what is going into it."""
    return _entry_page(request, dish=dish.strip()[:MAX_DISH_CHARS], mode=mode)


@router.post("/check", response_class=HTMLResponse, name="web.lookup_check")
async def check(
    request: Request,
    dish: str = Form(),
    mode: str = Form(default=""),
    ingredient: list[str] = Form(default=[]),
    ingredient_categories: str = Form(default=""),
    ingredient_service: IngredientService = Depends(get_ingredient_service),
    meals: MealService = Depends(get_meal_service),
    lookup: DishLookupService = Depends(get_dish_lookup_service),
) -> HTMLResponse:
    """Work out a version of the dish the index can support, whichever way in."""
    dish = dish.strip()
    own = mode == MODE_OWN
    # Read only when the radio asked for them, so an editor left filled by an
    # earlier attempt cannot steer a check the visitor asked the model to work out.
    listed = (
        confirmed_ingredients(ingredient, read_known_categories(ingredient_categories))
        if own
        else []
    )

    def _back(error: str | None = None, *, unrecognized: bool = False) -> HTMLResponse:
        # The rows as normalized, so a refused check shows what would actually be
        # checked rather than the blanks and repeats the editor lets through. A dish
        # nobody could place comes back on the other half of the form, because
        # listing it by hand is the only thing left to try.
        return _entry_page(
            request,
            dish=dish,
            mode=MODE_OWN if unrecognized else mode,
            ingredients=listed,
            error=error,
            unrecognized=unrecognized,
        )

    if not dish:
        return _back("Name the dish before checking it.")
    try:
        named = DishLookupRequest(dish=dish)
    except ValidationError:
        return _back(f"Keep the dish name under {MAX_DISH_CHARS} characters.")
    if own and len(listed) < MANUAL_MIN_INGREDIENTS:
        return _back(f"List at least {MANUAL_MIN_INGREDIENTS} ingredients.")

    proposed = LLMUsage()
    try:
        agent = _lookup_agent(request, ingredient_service, meals)
        if not own:
            proposal = await lookup.propose(named, agent=agent)
            if not proposal.recognized or not proposal.ingredients:
                # No dish in the text: say so, rather than spending the rewrite call
                # on nonsense and calling the result a version of something.
                return _back(unrecognized=True)
            listed, proposed = proposal.ingredients, proposal.usage
        rewrite = DishRewriteRequest.model_validate(
            {"dish": dish, "ingredients": [item.model_dump() for item in listed]}
        )
        assessment, adapted = await lookup.adapt(rewrite, agent=agent)
        state = LookupState(result=assessment, confirmed=rewrite.ingredients, adapted=adapted)
    except _STEP_FAILURES as exc:
        return _back(_failure_message(exc))
    return _safe_page(
        request,
        state,
        call=_rewrite_call(
            proposed, assessment.usage, adapted.usage, model=adapted.model or assessment.model
        ),
    )


@router.post("/adapt", response_class=HTMLResponse, name="web.lookup_adapt")
async def adapt_result(
    request: Request,
    state: str = Form(),
    ingredients: IngredientService = Depends(get_ingredient_service),
    meals: MealService = Depends(get_meal_service),
    lookup: DishLookupService = Depends(get_dish_lookup_service),
) -> HTMLResponse:
    """Run the rewrite again for a dish whose first attempt came up short."""
    current = _read_state(state)
    payload = DishRewriteRequest(dish=current.result.dish, ingredients=current.confirmed)
    try:
        agent = _lookup_agent(request, ingredients, meals)
        assessment, adapted = await lookup.adapt(payload, agent=agent)
        # The assessment comes back from the same cache row the page was built
        # from; taking the fresh one keeps the two halves of the page in step.
        current.result = assessment
        current.adapted = adapted
    except _STEP_FAILURES as exc:
        return _safe_page(request, current, error=_failure_message(exc))
    return _safe_page(
        request,
        current,
        call=_rewrite_call(
            assessment.usage, adapted.usage, model=adapted.model or assessment.model
        ),
    )


@router.post("/refine", response_class=HTMLResponse, name="web.lookup_refine")
async def refine(request: Request, state: str = Form()) -> HTMLResponse:
    """Open the version on the page back in the entry editor, ready to re-check."""
    current = _read_state(state)
    return _entry_page(
        request,
        dish=current.dish,
        mode=MODE_OWN,
        ingredients=current.ingredients,
        known=known_categories(current.ingredients),
    )


@router.post("/recipe", response_class=HTMLResponse, name="web.lookup_recipe")
async def write_recipe(
    request: Request,
    state: str = Form(),
    ingredients: IngredientService = Depends(get_ingredient_service),
    lookup: DishLookupService = Depends(get_dish_lookup_service),
) -> HTMLResponse:
    """Write a recipe for the dish on the page, straight off its card."""
    current = _read_state(state)
    if not current.ingredients:
        return _safe_page(request, current, error="There is no dish here to write a recipe for.")
    payload = LookupRecipeRequest(
        dish=current.dish,
        description=current.description,
        ingredients=[
            ConfirmedIngredient(name=item.name, category=item.category)
            for item in current.ingredients
        ],
        advisories=current.advisories,
    )
    try:
        agent = build_recipe_agent(LLMRequestConfig.from_headers(request), ingredients)
        recipe = await lookup.recipe(payload, agent=agent)
    except _STEP_FAILURES as exc:
        return _safe_page(request, current, error=_failure_message(exc))
    current.recipe = recipe
    return _safe_page(request, current, call=ModelCall("recipe", recipe.model, recipe.usage))


@router.post("/alternatives", response_class=HTMLResponse, name="web.lookup_alternatives")
async def suggest_alternatives(
    request: Request,
    state: str = Form(),
    goal: AlternativeGoal = Form(),
    ingredients: IngredientService = Depends(get_ingredient_service),
    meals: MealService = Depends(get_meal_service),
    lookup: DishLookupService = Depends(get_dish_lookup_service),
) -> HTMLResponse:
    """Suggest other dishes for one goal, once this one cannot be kept."""
    current = _read_state(state)
    if goal in current.alternatives:
        return _safe_page(request, current, goal=goal)

    try:
        payload = _alternatives_request(current.result, goal)
    except ValidationError:
        return _safe_page(request, current, error="There is nothing here to suggest against.")

    try:
        agent = _lookup_agent(request, ingredients, meals)
        suggestions = await lookup.alternatives(payload, agent=agent)
    except _STEP_FAILURES as exc:
        return _safe_page(request, current, goal=goal, error=_failure_message(exc))
    current.alternatives[goal] = suggestions
    return _safe_page(
        request,
        current,
        goal=goal,
        call=ModelCall("alternatives", suggestions.model, suggestions.usage),
    )


def _lookup_agent(
    request: Request, ingredients: IngredientService, meals: MealService
) -> DishLookupAgent:
    """Wire the dish-lookup agent to the provider this request asks for."""
    return build_dish_lookup_agent(LLMRequestConfig.from_headers(request), ingredients, meals)


def _alternatives_request(
    result: DishAssessmentResponse, goal: AlternativeGoal
) -> DishAlternativesRequest:
    """The suggestion prompt's inputs, drawn from an assessment the same way every time."""
    return DishAlternativesRequest(
        dish=result.dish,
        goal=goal,
        # Exactly the avoid-level ingredients the adaptations cover; reading them
        # off a separate filter would be a second, drifting notion of "avoid".
        avoid_ingredients=[name for entry in result.adaptations for name in entry.ingredients],
        # The dish's own safe parts, so suggestions lean on what already worked.
        prefer_ingredients=[
            item.name for item in result.ingredients if item.safety is SafetyLevel.SAFE
        ],
    )


def _rewrite_call(*parts: LLMUsage, model: str) -> ModelCall | None:
    """One usage line for a page several calls produced, or none when all were cached."""
    steps = [entry for part in parts for entry in part.steps]
    if not steps:
        return None
    return ModelCall(
        "safe",
        model,
        LLMUsage(
            calls=sum(part.calls for part in parts),
            input_tokens=sum(part.input_tokens for part in parts),
            output_tokens=sum(part.output_tokens for part in parts),
            total_tokens=sum(part.total_tokens for part in parts),
            steps=steps,
        ),
    )


def _read_state(raw: str) -> LookupState:
    """The result the page carried back, re-validated here."""
    try:
        return LookupState.model_validate_json(raw)
    except ValidationError:
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            detail="That result is no longer readable.",
            headers={"Location": "/lookup"},
        ) from None


def _entry_page(
    request: Request,
    *,
    dish: str = "",
    mode: str = "",
    ingredients: list[ProposedIngredient] | None = None,
    known: str = "",
    error: str | None = None,
    unrecognized: bool = False,
) -> HTMLResponse:
    """The one form the flow starts from, and the editor a re-check comes back to."""
    return templates.TemplateResponse(
        request,
        "lookup.html",
        {
            "dish": dish,
            "own": mode == MODE_OWN,
            "ingredients": ingredients or [],
            "known_categories": known,
            "error": error,
            "unrecognized": unrecognized,
            "max_dish_chars": MAX_DISH_CHARS,
            "manual_minimum": MANUAL_MIN_INGREDIENTS,
            "mode_own": MODE_OWN,
        },
    )


def _safe_page(
    request: Request,
    state: LookupState,
    *,
    goal: AlternativeGoal | None = None,
    error: str | None = None,
    call: ModelCall | None = None,
) -> HTMLResponse:
    """The version of the dish the index can support, or why there is not one."""
    return templates.TemplateResponse(
        request,
        "lookup_safe.html",
        {
            "state_json": state.model_dump_json(),
            "adapted": state.adapted,
            "advisories": state.advisories,
            "chips": dish_chips(state.ingredients, state.advisories, state.result, state.adapted),
            "swaps": swap_rows(state.result, state.adapted),
            "model": state.model,
            "recipe": state.recipe,
            "suggestions": state.alternatives.get(goal) if goal else None,
            "goal": goal,
            "goals": list(AlternativeGoal),
            "error": error,
            "call": call,
        },
    )


def _failure_message(exc: BaseException) -> str:
    """Page copy for a step the app could not complete."""
    if isinstance(exc, RateLimitExceeded):
        return "That's a lot of checks at once. Wait a minute, then try again."
    if isinstance(exc, LLMRejectedError):
        return str(exc)
    if isinstance(exc, LLMInvocationError):
        return "The model couldn't finish that step. Try again in a moment."
    return f"No AI provider is available for this: {exc}"
