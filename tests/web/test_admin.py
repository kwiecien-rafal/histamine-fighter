"""Page tests for the admin panel: the gate, the review queue, and the meal forms.

The index gate's policy edges are pinned as pure rules in test_admin_edit_gate.py. What is
asserted here is the panel end to end: who gets the sign-in form, what is put on screen,
what each write stores, where it redirects to, and what a refusal says.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.security import create_access_token
from app.enums import ApprovalStatus, Compatibility, MealType, Role
from app.models import CuratedMeal, HistamineIngredient
from app.models.user import User
from app.schemas.admin import AdminMealUpdate
from app.schemas.meal import (
    MAX_CONFIRMED_INGREDIENTS,
    MAX_DESCRIPTION_CHARS,
    MAX_DISH_CHARS,
    MAX_INGREDIENT_CHARS,
)
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD
from tests.web.factories import add_curated_meal


async def _seed_index(session: AsyncSession) -> None:
    """The index readings a submitted meal can be judged on: cleared, flagged, cautioned."""
    session.add_all(
        [
            HistamineIngredient(
                name="courgette",
                sources=["test"],
                compatibility=Compatibility.WELL_TOLERATED,
                category="vegetable",
            ),
            HistamineIngredient(
                name="parmesan",
                sources=["test"],
                compatibility=Compatibility.INCOMPATIBLE,
                category="aged hard cheese",
            ),
            HistamineIngredient(
                name="spinach",
                sources=["test"],
                compatibility=Compatibility.MODERATELY_COMPATIBLE,
                category="vegetable",
            ),
        ]
    )
    await session.flush()


def _meal_form(**overrides: object) -> dict[str, object]:
    """A complete meal submission, so a test only states the field it is about."""
    return {
        "meal_type": MealType.LUNCH.value,
        "name": "Courgette ribbon salad",
        "description": "raw courgette ribbons with olive oil and fresh herbs",
        "ingredient": ["courgette", "olive oil"],
        "recipe": "Peel into ribbons.\nToss with oil.",
        "tags": "fresh, quick",
    } | overrides


async def _reload_meal(session: AsyncSession, meal: CuratedMeal) -> CuratedMeal:
    """Re-read a curated row, flushing the request's pending writes on the way."""
    return (
        await session.execute(select(CuratedMeal).where(CuratedMeal.id == meal.id))
    ).scalar_one()


# --- the gate ---------------------------------------------------------------------


async def test_an_anonymous_visitor_gets_the_sign_in_form(client: AsyncClient) -> None:
    response = await client.get("/admin")

    assert response.status_code == 200
    assert 'action="/admin/login"' in response.text
    assert "Curated pool" not in response.text
    # Privileged either way, so nothing along the way may keep it.
    assert response.headers["cache-control"] == "no-store"


async def test_a_signed_in_visitor_without_admin_is_told_so(user_client: AsyncClient) -> None:
    response = await user_client.get("/admin")

    assert response.status_code == 200
    assert "not an admin account" in response.text
    assert 'action="/admin/login"' not in response.text


async def test_a_write_from_an_anonymous_visitor_goes_back_to_the_form(
    client: AsyncClient, session: AsyncSession
) -> None:
    meal = await add_curated_meal(session, approval_status=ApprovalStatus.PENDING)

    response = await client.post(f"/admin/ui/meals/{meal.id}/approve")

    assert response.status_code == 303
    assert response.headers["location"] == "/admin"
    assert (await _reload_meal(session, meal)).approval_status is ApprovalStatus.PENDING


@pytest.mark.parametrize("signed_in", [False, True])
@pytest.mark.parametrize(
    "path",
    [
        "/admin/ui/meals",
        "/admin/ui/meals/{row_id}",
        "/admin/ui/meals/{row_id}/approve",
        "/admin/ui/meals/{row_id}/reject",
        "/admin/ui/meals/{row_id}/delete",
    ],
)
async def test_every_write_refuses_a_visitor_without_admin(
    client: AsyncClient, public_user: User, path: str, signed_in: bool
) -> None:
    """Neither an anonymous visitor nor a public account gets past the gate."""
    if signed_in:
        token = create_access_token(str(public_user.id), token_version=public_user.token_version)
        client.cookies.set(settings.session_cookie_name, token)

    response = await client.post(path.format(row_id=uuid4()), data=_meal_form())

    assert response.status_code == 303
    assert response.headers["location"] == "/admin"


async def test_the_panel_shows_the_pool(authenticated_client: AsyncClient) -> None:
    response = await authenticated_client.get("/admin")

    assert response.status_code == 200
    assert "Curated pool" in response.text


# --- signing in -------------------------------------------------------------------


async def test_signing_in_opens_a_session(client: AsyncClient, admin_user: User) -> None:
    response = await client.post(
        "/admin/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/admin"
    assert client.cookies.get(settings.session_cookie_name)


async def test_a_wrong_password_says_nothing_about_the_account(
    client: AsyncClient, admin_user: User
) -> None:
    response = await client.post("/admin/login", data={"email": ADMIN_EMAIL, "password": "not-it"})

    assert response.status_code == 200
    assert "Incorrect email or password." in response.text
    assert client.cookies.get(settings.session_cookie_name) is None


async def test_a_non_admin_account_cannot_sign_in_here(
    client: AsyncClient, public_user: User
) -> None:
    response = await client.post(
        "/admin/login", data={"email": public_user.email, "password": ADMIN_PASSWORD}
    )

    assert response.status_code == 200
    assert "Incorrect email or password." in response.text


async def test_signing_out_ends_the_session(client: AsyncClient, admin_user: User) -> None:
    """Driven through the real sign-in so the cookie under test is the server's own."""
    await client.post("/admin/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert "Curated pool" in (await client.get("/admin")).text

    response = await client.post("/admin/logout")

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert 'action="/admin/login"' in (await client.get("/admin")).text


async def test_signing_out_without_a_session_is_harmless(client: AsyncClient) -> None:
    response = await client.post("/admin/logout")

    assert response.status_code == 303
    assert response.headers["location"] == "/"


# --- the curated pool -------------------------------------------------------------


async def test_the_pool_shows_what_an_approval_rests_on(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    await add_curated_meal(
        session,
        name="Herb spaghetti",
        approval_status=ApprovalStatus.PENDING,
        cautioned=[{"name": "spinach", "note": "fresh only"}],
    )

    response = await authenticated_client.get("/admin")

    assert response.status_code == 200
    assert "Herb spaghetti" in response.text
    assert "courgette" in response.text
    assert "fresh only" in response.text


async def test_the_pool_lists_one_review_state_at_a_time(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    await add_curated_meal(session, name="Waiting", approval_status=ApprovalStatus.PENDING)
    await add_curated_meal(session, name="Published", approval_status=ApprovalStatus.APPROVED)

    pending = await authenticated_client.get("/admin")
    approved = await authenticated_client.get("/admin?status=approved")

    assert "Waiting" in pending.text and "Published" not in pending.text
    assert "Published" in approved.text and "Waiting" not in approved.text


async def test_an_unknown_review_state_falls_back_to_the_queue(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    await add_curated_meal(session, name="Waiting", approval_status=ApprovalStatus.PENDING)

    response = await authenticated_client.get("/admin?status=whatever")

    assert response.status_code == 200
    assert "Waiting" in response.text


@pytest.mark.parametrize(
    ("action", "expected"),
    [("approve", ApprovalStatus.APPROVED), ("reject", ApprovalStatus.REJECTED)],
)
async def test_a_decision_moves_the_meal_and_returns_to_its_tab(
    authenticated_client: AsyncClient,
    session: AsyncSession,
    action: str,
    expected: ApprovalStatus,
) -> None:
    meal = await add_curated_meal(session, approval_status=ApprovalStatus.PENDING)

    response = await authenticated_client.post(
        f"/admin/ui/meals/{meal.id}/{action}", data={"status": "pending"}
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/admin?status=pending#curated"
    assert (await _reload_meal(session, meal)).approval_status is expected


async def test_an_approval_stamps_who_signed_off_and_a_rejection_clears_it(
    authenticated_client: AsyncClient, session: AsyncSession, admin_user: User
) -> None:
    meal = await add_curated_meal(session, approval_status=ApprovalStatus.PENDING)

    await authenticated_client.post(f"/admin/ui/meals/{meal.id}/approve")
    approved = await _reload_meal(session, meal)
    assert approved.approved_by == admin_user.email
    assert approved.approved_at is not None

    await authenticated_client.post(f"/admin/ui/meals/{meal.id}/reject")
    rejected = await _reload_meal(session, meal)
    assert rejected.approved_by is None
    assert rejected.approved_at is None


async def test_the_pool_lists_the_oldest_meal_first(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    for name, day in (("Newer dish", 2), ("Older dish", 1)):
        await add_curated_meal(
            session,
            name=name,
            approval_status=ApprovalStatus.PENDING,
            created_at=datetime(2026, 1, day, tzinfo=UTC),
        )

    page = (await authenticated_client.get("/admin")).text

    assert page.index("Older dish") < page.index("Newer dish")


async def test_removing_a_meal_drops_the_row(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    meal = await add_curated_meal(session, approval_status=ApprovalStatus.PENDING)

    response = await authenticated_client.post(f"/admin/ui/meals/{meal.id}/delete")

    assert response.status_code == 303
    await session.flush()
    remaining = (
        await session.execute(select(CuratedMeal).where(CuratedMeal.id == meal.id))
    ).scalar_one_or_none()
    assert remaining is None


async def test_deciding_a_meal_that_is_already_gone_just_returns(
    authenticated_client: AsyncClient,
) -> None:
    response = await authenticated_client.post(f"/admin/ui/meals/{uuid4()}/approve")

    assert response.status_code == 303
    assert response.headers["location"] == "/admin?status=pending#curated"


# --- writing a meal by hand -------------------------------------------------------


async def test_a_hand_written_meal_lands_pending(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    await _seed_index(session)

    response = await authenticated_client.post("/admin/ui/meals", data=_meal_form())

    assert response.status_code == 303
    assert response.headers["location"] == "/admin#curated"
    stored = (await session.execute(select(CuratedMeal))).scalar_one()
    assert stored.approval_status is ApprovalStatus.PENDING
    assert [item["name"] for item in stored.ingredients] == ["courgette", "olive oil"]
    assert stored.recipe == ["Peel into ribbons.", "Toss with oil."]
    assert stored.tags == ["fresh", "quick"]


async def test_a_meal_without_a_name_says_which_field(
    authenticated_client: AsyncClient,
) -> None:
    response = await authenticated_client.post("/admin/ui/meals", data=_meal_form(name="  "))

    assert response.status_code == 200
    assert "Give the meal a name." in response.text
    # The rest of the submission comes back, so only the bad field is retyped.
    assert "raw courgette ribbons" in response.text


async def test_a_flagged_ingredient_stops_the_save_once(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    await _seed_index(session)

    response = await authenticated_client.post(
        "/admin/ui/meals", data=_meal_form(ingredient=["courgette", "parmesan"])
    )

    assert response.status_code == 200
    assert "parmesan (avoid)" in response.text
    assert 'name="confirm_flagged"' in response.text
    assert (await session.execute(select(CuratedMeal))).first() is None


async def test_a_flagged_ingredient_can_be_confirmed_past(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    await _seed_index(session)

    response = await authenticated_client.post(
        "/admin/ui/meals",
        data=_meal_form(ingredient=["courgette", "parmesan"], confirm_flagged="true"),
    )

    assert response.status_code == 303
    stored = (await session.execute(select(CuratedMeal))).scalar_one()
    # Recorded on the row, so the approving admin sees what was waved through.
    assert stored.unverified_ingredients == ["parmesan (avoid)"]


async def test_an_unindexed_ingredient_is_recorded_not_refused(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    await _seed_index(session)

    response = await authenticated_client.post(
        "/admin/ui/meals", data=_meal_form(ingredient=["courgette", "mystery spice"])
    )

    assert response.status_code == 303
    stored = (await session.execute(select(CuratedMeal))).scalar_one()
    assert stored.unverified_ingredients == ["mystery spice"]


async def test_a_depends_ingredient_and_a_risky_recipe_mention_are_allowed(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    await _seed_index(session)

    response = await authenticated_client.post(
        "/admin/ui/meals",
        data=_meal_form(ingredient=["spinach"], recipe="A little parmesan is fine in moderation."),
    )

    assert response.status_code == 303
    stored = (await session.execute(select(CuratedMeal))).scalar_one()
    assert stored.unverified_ingredients == []
    assert [item["name"] for item in stored.cautioned_ingredients] == ["spinach"]


# --- editing a curated meal -------------------------------------------------------


async def test_the_edit_form_arrives_filled_in(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    meal = await add_curated_meal(session, approval_status=ApprovalStatus.PENDING)

    response = await authenticated_client.get(f"/admin/ui/meals/{meal.id}")

    assert response.status_code == 200
    assert 'value="courgette"' in response.text
    assert "Peel into ribbons." in response.text


async def test_only_a_pending_meal_opens_an_edit_form(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    meal = await add_curated_meal(session, approval_status=ApprovalStatus.APPROVED)

    response = await authenticated_client.get(f"/admin/ui/meals/{meal.id}")

    assert response.status_code == 303
    assert response.headers["location"] == "/admin"


async def test_an_edit_rewrites_the_meal(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    await _seed_index(session)
    meal = await add_curated_meal(session, approval_status=ApprovalStatus.PENDING)

    response = await authenticated_client.post(
        f"/admin/ui/meals/{meal.id}", data=_meal_form(name="Renamed salad")
    )

    assert response.status_code == 303
    assert (await _reload_meal(session, meal)).name == "Renamed salad"


async def test_an_edit_rechecks_the_ingredients_against_the_index(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    await _seed_index(session)
    meal = await add_curated_meal(session, approval_status=ApprovalStatus.PENDING)
    path = f"/admin/ui/meals/{meal.id}"

    await authenticated_client.post(
        path, data=_meal_form(ingredient=["courgette", "mystery spice"])
    )
    assert (await _reload_meal(session, meal)).unverified_ingredients == ["mystery spice"]

    flagged = _meal_form(ingredient=["courgette", "parmesan"])
    refused = await authenticated_client.post(path, data=flagged)
    assert "parmesan (avoid)" in refused.text
    names = [item["name"] for item in (await _reload_meal(session, meal)).ingredients]
    assert names == ["courgette", "mystery spice"]

    confirmed = await authenticated_client.post(path, data=flagged | {"confirm_flagged": "true"})
    assert confirmed.status_code == 303
    assert (await _reload_meal(session, meal)).unverified_ingredients == ["parmesan (avoid)"]


async def test_an_approved_meal_cannot_be_rewritten(
    authenticated_client: AsyncClient, session: AsyncSession
) -> None:
    meal = await add_curated_meal(session, approval_status=ApprovalStatus.APPROVED)

    response = await authenticated_client.post(
        f"/admin/ui/meals/{meal.id}", data=_meal_form(name="Renamed salad")
    )

    assert response.headers["location"] == "/admin"
    assert (await _reload_meal(session, meal)).name == "Courgette ribbon salad"


def test_an_edit_is_capped() -> None:
    """Over-long values are cut to the shared bounds rather than rejected."""
    long_name = "x" * (MAX_INGREDIENT_CHARS + 50)
    update = AdminMealUpdate.model_validate(
        {
            "name": "n" * (MAX_DISH_CHARS + 50),
            "description": "d" * (MAX_DESCRIPTION_CHARS + 50),
            "ingredients": [{"name": long_name}, *({"name": f"item {n}"} for n in range(30))],
        }
    )

    assert len(update.name) == MAX_DISH_CHARS
    assert len(update.description) == MAX_DESCRIPTION_CHARS
    assert len(update.ingredients) == MAX_CONFIRMED_INGREDIENTS
    assert len(update.ingredients[0].name) == MAX_INGREDIENT_CHARS


async def test_an_admin_keeps_the_panel_after_a_role_change(
    authenticated_client: AsyncClient, session: AsyncSession, admin_user: User
) -> None:
    admin_user.role = Role.USER
    await session.flush()

    response = await authenticated_client.get("/admin")

    assert "not an admin account" in response.text
