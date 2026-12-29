from uuid import UUID

from fastapi import Depends
from fastapi.security import APIKeyCookie
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.dish_lookup import DishLookupAgent
from app.agents.recipe import RecipeAgent
from app.config import settings
from app.core.security import TokenError, decode_access_token
from app.db.session import get_session
from app.llm.config import LLMRequestConfig
from app.llm.langchain_factory import build_chat_model
from app.models.user import User
from app.services.dish_lookup_service import DishLookupService
from app.services.ingredient_service import IngredientService
from app.services.meal_review_service import MealReviewService
from app.services.meal_service import MealService
from app.services.user_service import UserService

# auto_error=False so a missing cookie reaches get_current_user_optional as None.
_cookie_scheme = APIKeyCookie(name=settings.session_cookie_name, auto_error=False)


def get_ingredient_service(
    session: AsyncSession = Depends(get_session),
) -> IngredientService:
    return IngredientService(session)


def get_dish_lookup_service() -> DishLookupService:
    return DishLookupService()


def get_meal_service(
    session: AsyncSession = Depends(get_session),
) -> MealService:
    return MealService(session)


def get_user_service(
    session: AsyncSession = Depends(get_session),
) -> UserService:
    return UserService(session)


def get_meal_review_service(
    session: AsyncSession = Depends(get_session),
) -> MealReviewService:
    return MealReviewService(session)


async def get_current_user_optional(
    token: str | None = Depends(_cookie_scheme),
    user_service: UserService = Depends(get_user_service),
) -> User | None:
    """Resolve the current user if a valid session rides the request, else None."""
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


def build_dish_lookup_agent(
    config: LLMRequestConfig = Depends(LLMRequestConfig.from_headers),
    service: IngredientService = Depends(get_ingredient_service),
) -> DishLookupAgent:
    """Wire a request-scoped dish-lookup agent: chat model and index."""
    chat = build_chat_model(config, allow_server_key=not settings.public_deployment)
    return DishLookupAgent(chat=chat, service=service)


def build_recipe_agent(
    config: LLMRequestConfig = Depends(LLMRequestConfig.from_headers),
    service: IngredientService = Depends(get_ingredient_service),
) -> RecipeAgent:
    """Wire a request-scoped recipe agent; same key rules as the dish lookup."""
    chat = build_chat_model(config, allow_server_key=not settings.public_deployment)
    return RecipeAgent(chat=chat, service=service)
