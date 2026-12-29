from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import APIKeyCookie
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.dish_lookup import DishLookupAgent
from app.agents.recipe import RecipeAgent
from app.config import settings
from app.core.security import TokenError, decode_access_token
from app.db.session import get_session
from app.embeddings import get_embedder
from app.enums import Role
from app.llm.config import LLMRequestConfig
from app.llm.langchain_factory import build_chat_model
from app.models.user import User
from app.services.dish_lookup_service import DishLookupService
from app.services.ingredient_service import IngredientService
from app.services.lookup_cache_service import LookupCacheService
from app.services.meal_review_service import MealReviewService
from app.services.meal_service import MealService
from app.services.user_service import UserService

# auto_error=False so a missing cookie reaches get_current_user as None and is
# answered with 401. The scheme reads the session cookie and documents cookie auth
# in the OpenAPI docs.
_cookie_scheme = APIKeyCookie(name=settings.session_cookie_name, auto_error=False)


def get_ingredient_service(
    session: AsyncSession = Depends(get_session),
) -> IngredientService:
    return IngredientService(session)


def get_lookup_cache_service(
    session: AsyncSession = Depends(get_session),
    ingredient_service: IngredientService = Depends(get_ingredient_service),
) -> LookupCacheService:
    # The ingredient service powers the re-grade that a cached assessment must
    # pass before it is served.
    return LookupCacheService(session, ingredient_service)


def get_dish_lookup_service(
    cache: LookupCacheService = Depends(get_lookup_cache_service),
) -> DishLookupService:
    return DishLookupService(cache)


def get_meal_service(
    session: AsyncSession = Depends(get_session),
) -> MealService:
    # get_embedder returns the process-wide singleton; the service takes it by
    # constructor so a test can inject a deterministic stand-in instead.
    return MealService(session, get_embedder())


def get_user_service(
    session: AsyncSession = Depends(get_session),
) -> UserService:
    return UserService(session)


def get_meal_review_service(
    session: AsyncSession = Depends(get_session),
) -> MealReviewService:
    return MealReviewService(session)


async def _resolve_session_user(token: str | None, user_service: UserService) -> User | None:
    """Resolve the session cookie to a live user, or None."""
    if token is None:
        return None
    try:
        claims = decode_access_token(token)
        user_id = UUID(claims.subject)
    except (TokenError, ValueError):
        return None
    user = await user_service.get_by_id(user_id)
    if user is None or not user.is_active or user.token_version != claims.token_version:
        return None
    return user


async def get_current_user(
    token: str | None = Depends(_cookie_scheme),
    user_service: UserService = Depends(get_user_service),
) -> User:
    """Resolve the current user from the session cookie, or raise 401."""
    user = await _resolve_session_user(token, user_service)
    if user is None:
        raise _unauthorized()
    return user


async def get_current_user_optional(
    token: str | None = Depends(_cookie_scheme),
    user_service: UserService = Depends(get_user_service),
) -> User | None:
    """Resolve the current user if a valid session rides the request, else None."""
    return await _resolve_session_user(token, user_service)


def require_admin(user: User = Depends(get_current_user)) -> User:
    """Gate a route to admins, running get_current_user (authN) first."""
    if user.role is not Role.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required.",
        )
    return user


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials.",
    )


def build_dish_lookup_agent(
    config: LLMRequestConfig = Depends(LLMRequestConfig.from_headers),
    service: IngredientService = Depends(get_ingredient_service),
    meal_service: MealService = Depends(get_meal_service),
) -> DishLookupAgent:
    """Wire a request-scoped dish-lookup agent: chat model, index, and meal pool."""
    chat = build_chat_model(config, allow_server_key=not settings.public_deployment)
    return DishLookupAgent(chat=chat, service=service, meal_service=meal_service)


def build_recipe_agent(
    config: LLMRequestConfig = Depends(LLMRequestConfig.from_headers),
    service: IngredientService = Depends(get_ingredient_service),
) -> RecipeAgent:
    """Wire a request-scoped recipe agent; same key rules as the dish lookup."""
    chat = build_chat_model(config, allow_server_key=not settings.public_deployment)
    return RecipeAgent(chat=chat, service=service)
