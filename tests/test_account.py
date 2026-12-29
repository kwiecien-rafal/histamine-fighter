"""Account deletion, session minting, and the password login's refusal of public accounts."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import Response
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.session_cookie import mint_session
from app.enums import SafetyLevel, SaveSource
from app.models.magic_link_token import MagicLinkToken
from app.models.saved_meal import SavedMeal
from app.models.usage_counter import UsageCounter
from app.models.user import User
from app.services.auth_service import AuthService, SelfServeDeletionRefused
from app.services.email_service import EmailService
from app.services.magic_link_service import MagicLinkService
from app.services.user_service import UserService
from tests.fakes import FakeQuotaService, refusing_http_client


async def test_deletion_erases_the_account_and_its_data(
    user_client: AsyncClient, session: AsyncSession, public_user: User
) -> None:
    session.add(UsageCounter(scope="user", key=str(public_user.id), date=date.today(), count=3))
    session.add(
        MagicLinkToken(
            email=public_user.email,
            code_hash="x",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
    )
    session.add(
        SavedMeal(
            user_id=public_user.id,
            source=SaveSource.LOOKUP,
            source_key="spaghetti",
            name="Spaghetti",
            description="a saved dish",
            ingredients=[{"name": "courgette", "category": None}],
            model="fake/test",
            verdict=SafetyLevel.SAFE,
        )
    )
    await session.flush()

    resp = await user_client.post("/account/delete")

    assert resp.status_code == 303
    assert f'{settings.session_cookie_name}=""' in resp.headers["set-cookie"]
    # In production get_session commits (and so flushes) at request end; the test
    # session skips the commit for rollback isolation, so flush explicitly.
    await session.flush()
    session.expire_all()
    assert await session.get(User, public_user.id) is None
    counters = (await session.execute(select(UsageCounter))).scalars().all()
    assert counters == []
    tokens = (await session.execute(select(MagicLinkToken))).scalars().all()
    assert tokens == []
    saves = (await session.execute(select(SavedMeal))).scalars().all()
    assert saves == []

    # The cookie is gone from the jar, so the session is over.
    assert (await user_client.get("/account")).status_code == 303


# --- session minting and revocation --------------------------------------------------


def _max_age(response: Response) -> int:
    cookie = response.headers["set-cookie"]
    for part in cookie.split(";"):
        name, _, value = part.strip().partition("=")
        if name.lower() == "max-age":
            return int(value)
    raise AssertionError(f"no Max-Age in {cookie!r}")


def test_public_users_get_the_long_session(public_user: User) -> None:
    response = Response()

    mint_session(response, public_user)

    assert _max_age(response) == settings.user_session_cookie_max_age


def test_mint_session_refuses_admin_accounts(admin_user: User) -> None:
    # Public login refuses admins upstream; this guard keeps a future call site
    # from ever handing a month-long cookie to an admin account.
    with pytest.raises(ValueError, match="admin"):
        mint_session(Response(), admin_user)


async def test_self_serve_deletion_refuses_admin_accounts(
    session: AsyncSession, admin_user: User
) -> None:
    http_client = refusing_http_client()
    auth = AuthService(
        session,
        MagicLinkService(session),
        UserService(session),
        FakeQuotaService(),  # type: ignore[arg-type]
        EmailService(http_client),
        http_client,
    )

    with pytest.raises(SelfServeDeletionRefused):
        await auth.erase_account(admin_user)
