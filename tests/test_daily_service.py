"""Tests for the daily board service: locked/revealed decisions and review.

These run against the test database (the conftest ``session`` fixture). The
locked/revealed logic takes an explicit ``now``, so the clock is deterministic
without patching.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.enums import ApprovalStatus, MealType
from app.models import DailySuggestion
from app.services.daily_service import DailyService

_DAY = date(2026, 6, 16)
_REVEAL = datetime(2026, 6, 16, 10, tzinfo=UTC)
_BEFORE = datetime(2026, 6, 16, 9, tzinfo=UTC)
_AFTER = datetime(2026, 6, 16, 11, tzinfo=UTC)


def _content(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "description": "raw courgette ribbons with olive oil and fresh herbs",
        "ingredients": [{"name": "courgette", "category": "vegetable"}],
        "recipe": ["Peel into ribbons.", "Toss with oil and herbs."],
        "tags": ["fresh"],
    }


async def _add(
    session: AsyncSession,
    *,
    meal_type: MealType,
    on: date = _DAY,
    reveal_at: datetime = _REVEAL,
    approval_status: ApprovalStatus = ApprovalStatus.APPROVED,
    name: str | None = None,
    trace: list[dict[str, Any]] | None = None,
    usage: dict[str, Any] | None = None,
    model: str = "fake/test",
) -> DailySuggestion:
    row = DailySuggestion(
        suggestion_date=on,
        meal_type=meal_type,
        content=_content(name or f"{meal_type.value} salad"),
        model=model,
        usage=usage,
        reasoning_trace=trace or [{"kind": "verify", "text": f"{meal_type.value} cleared."}],
        reveal_at=reveal_at,
        approval_status=approval_status,
    )
    session.add(row)
    await session.flush()
    return row


# --- board_for: locked vs. revealed ----------------------------------------------


async def test_board_revealed_past_reveal_and_approved(session: AsyncSession) -> None:
    await _add(session, meal_type=MealType.BREAKFAST)
    await _add(session, meal_type=MealType.LUNCH)

    board = await DailyService(session).board_for(_DAY, now=_AFTER)

    assert board.status == "revealed"
    assert board.date == _DAY
    assert board.model == "fake/test"
    assert [card.meal_type for card in board.meals] == [MealType.BREAKFAST, MealType.LUNCH]
    assert all(card.model == "fake/test" for card in board.meals)


async def test_board_locked_before_reveal_time(session: AsyncSession) -> None:
    await _add(session, meal_type=MealType.BREAKFAST)

    board = await DailyService(session).board_for(_DAY, now=_BEFORE)

    assert board.status == "locked"
    assert board.reveal_at == _REVEAL


async def test_board_locked_when_nothing_approved(session: AsyncSession) -> None:
    await _add(session, meal_type=MealType.BREAKFAST, approval_status=ApprovalStatus.PENDING)

    board = await DailyService(session).board_for(_DAY, now=_AFTER)

    assert board.status == "locked"
    assert board.reveal_at == _REVEAL


async def test_board_with_no_rows_is_locked_with_no_reveal_at(session: AsyncSession) -> None:
    board = await DailyService(session).board_for(_DAY, now=_AFTER)

    assert board.status == "locked"
    assert board.reveal_at is None


async def test_revealed_board_drops_unapproved_meals(session: AsyncSession) -> None:
    await _add(session, meal_type=MealType.BREAKFAST, approval_status=ApprovalStatus.APPROVED)
    await _add(session, meal_type=MealType.LUNCH, approval_status=ApprovalStatus.REJECTED)
    await _add(session, meal_type=MealType.DINNER, approval_status=ApprovalStatus.PENDING)

    board = await DailyService(session).board_for(_DAY, now=_AFTER)

    assert board.status == "revealed"
    assert [card.meal_type for card in board.meals] == [MealType.BREAKFAST]


async def test_cards_follow_meal_order_and_carry_their_own_trace(session: AsyncSession) -> None:
    # Inserted out of order; the board sorts into natural meal order, not by id, and each
    # card carries only its own meal's steps (the per-card "watch how it was composed").
    await _add(session, meal_type=MealType.DINNER, trace=[{"kind": "verify", "text": "d"}])
    await _add(session, meal_type=MealType.BREAKFAST, trace=[{"kind": "verify", "text": "b"}])

    board = await DailyService(session).board_for(_DAY, now=_AFTER)

    assert board.status == "revealed"
    assert [card.meal_type for card in board.meals] == [MealType.BREAKFAST, MealType.DINNER]
    assert [[event.text for event in card.trace] for card in board.meals] == [["b"], ["d"]]


async def test_card_trace_drops_model_draft_events(session: AsyncSession) -> None:
    # `draft` is the model's own prose; the public board shows only code-authored steps.
    await _add(
        session,
        meal_type=MealType.BREAKFAST,
        trace=[
            {"kind": "draft", "text": "thinking out loud about breakfast"},
            {"kind": "verify", "text": "cleared the index"},
        ],
    )

    board = await DailyService(session).board_for(_DAY, now=_AFTER)

    assert board.status == "revealed"
    assert [event.kind for event in board.meals[0].trace] == ["verify"]


async def test_revealed_board_totals_usage_across_meals(session: AsyncSession) -> None:
    await _add(
        session,
        meal_type=MealType.BREAKFAST,
        usage={"calls": 3, "input_tokens": 100, "output_tokens": 40, "total_tokens": 140},
    )
    await _add(
        session,
        meal_type=MealType.LUNCH,
        usage={"calls": 2, "input_tokens": 50, "output_tokens": 10, "total_tokens": 60},
    )

    board = await DailyService(session).board_for(_DAY, now=_AFTER)

    assert board.status == "revealed"
    assert board.usage.calls == 5
    assert board.usage.total_tokens == 200


async def test_revealed_board_usage_is_zero_when_unrecorded(session: AsyncSession) -> None:
    await _add(session, meal_type=MealType.BREAKFAST, usage=None)

    board = await DailyService(session).board_for(_DAY, now=_AFTER)

    assert board.status == "revealed"
    assert board.usage.calls == 0


async def test_public_card_omits_unverified_ingredients(session: AsyncSession) -> None:
    # Unverified ingredients are admin-review context, never shown on the public card.
    row = await _add(session, meal_type=MealType.BREAKFAST)
    row.content = {**row.content, "unverified_ingredients": ["mystery spice"]}
    await session.flush()

    board = await DailyService(session).board_for(_DAY, now=_AFTER)

    assert board.status == "revealed"
    assert "unverified_ingredients" not in board.meals[0].model_dump()


async def test_board_ignores_other_dates(session: AsyncSession) -> None:
    await _add(session, meal_type=MealType.BREAKFAST, on=date(2026, 6, 15))

    board = await DailyService(session).board_for(_DAY, now=_AFTER)

    assert board.status == "locked"
    assert board.reveal_at is None


# --- reveal time -----------------------------------------------------------------


async def test_reveal_at_for_keeps_the_hour_for_a_future_date(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "daily_reveal_hour_utc", 10)
    now = datetime(2026, 6, 16, 8, tzinfo=UTC)

    reveal = DailyService(session).reveal_at_for(date(2026, 6, 17), now=now)

    assert reveal == datetime(2026, 6, 17, 10, tzinfo=UTC)


async def test_reveal_at_for_clamps_a_same_day_board_to_now(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A board for today reveals as soon as it is approved, not at an hour still ahead.
    monkeypatch.setattr(settings, "daily_reveal_hour_utc", 10)
    now = datetime(2026, 6, 16, 8, tzinfo=UTC)

    reveal = DailyService(session).reveal_at_for(date(2026, 6, 16), now=now)

    assert reveal == now


# --- queue ------------------------------------------------------------------------


async def test_list_queue_excludes_dates_past_the_horizon(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The queue is bounded to the furthest date either path can fill, so a row far in the
    # future stays out of the admin view and the response keeps a fixed size.
    monkeypatch.setattr(settings, "daily_queue_max_ahead_days", 3)
    monkeypatch.setattr(settings, "daily_cron_horizon_days", 1)
    today = date(2026, 6, 16)
    await _add(session, meal_type=MealType.BREAKFAST, on=today)
    await _add(
        session,
        meal_type=MealType.BREAKFAST,
        on=today + timedelta(days=10),
        reveal_at=datetime(2026, 6, 26, 10, tzinfo=UTC),
    )

    days = await DailyService(session).list_queue(today=today)

    assert [day.date for day in days] == [today]


# --- review: approve, reject ------------------------------------------------------


async def test_approve_stamps_actor_and_time(session: AsyncSession) -> None:
    row = await _add(session, meal_type=MealType.BREAKFAST, approval_status=ApprovalStatus.PENDING)

    updated = await DailyService(session).approve(row.id, actor="admin@example.com")

    assert updated is not None
    assert updated.approval_status is ApprovalStatus.APPROVED
    assert updated.approved_by == "admin@example.com"
    assert updated.approved_at is not None


async def test_reject_clears_any_approval_stamp(session: AsyncSession) -> None:
    row = await _add(session, meal_type=MealType.BREAKFAST, approval_status=ApprovalStatus.APPROVED)
    row.approved_by = "admin@example.com"
    row.approved_at = _REVEAL
    await session.flush()

    updated = await DailyService(session).reject(row.id)

    assert updated is not None
    assert updated.approval_status is ApprovalStatus.REJECTED
    assert updated.approved_by is None
    assert updated.approved_at is None


async def test_approve_unknown_suggestion_returns_none(session: AsyncSession) -> None:
    from uuid import UUID

    result = await DailyService(session).approve(
        UUID("00000000-0000-0000-0000-000000000000"), actor="admin@example.com"
    )

    assert result is None


# --- prune ------------------------------------------------------------------------


async def test_prune_before_removes_older_dates_and_keeps_the_cutoff(session: AsyncSession) -> None:
    cutoff = date(2026, 6, 16)
    old_reveal = datetime(2026, 6, 14, 10, tzinfo=UTC)
    await _add(session, meal_type=MealType.BREAKFAST, on=date(2026, 6, 14), reveal_at=old_reveal)
    await _add(session, meal_type=MealType.LUNCH, on=date(2026, 6, 14), reveal_at=old_reveal)
    kept = await _add(session, meal_type=MealType.BREAKFAST, on=cutoff)

    removed = await DailyService(session).prune_before(cutoff)

    # The window is inclusive of its oldest day, so the cutoff date itself survives.
    assert removed == 2
    assert await DailyService(session).get(kept.id) is not None


async def test_prune_before_removes_nothing_when_all_within_window(session: AsyncSession) -> None:
    await _add(session, meal_type=MealType.BREAKFAST, on=_DAY)

    removed = await DailyService(session).prune_before(date(2026, 6, 14))

    assert removed == 0


# --- recent_meal_names: the composer's do-not-repeat list ---------------------------


async def test_recent_meal_names_reads_the_window_newest_first(session: AsyncSession) -> None:
    await _add(session, meal_type=MealType.LUNCH, on=_DAY, name="Fennel traybake")
    await _add(
        session,
        meal_type=MealType.DINNER,
        on=_DAY - timedelta(days=3),
        name="Millet porridge",
        approval_status=ApprovalStatus.PENDING,
    )
    await _add(
        session,
        meal_type=MealType.SNACK,
        on=_DAY - timedelta(days=20),
        name="Ancient snack",
    )

    names = await DailyService(session).recent_meal_names(before=_DAY, days=14)

    # The target date itself is included; the row past the window is not.
    assert names == ["Fennel traybake", "Millet porridge"]


async def test_recent_meal_names_dedupes_case_insensitively(session: AsyncSession) -> None:
    await _add(session, meal_type=MealType.LUNCH, on=_DAY, name="Fennel Traybake")
    await _add(
        session, meal_type=MealType.DINNER, on=_DAY - timedelta(days=1), name="fennel traybake"
    )

    names = await DailyService(session).recent_meal_names(before=_DAY, days=14)

    assert names == ["Fennel Traybake"]


async def test_recent_meal_names_zero_days_disables_the_list(session: AsyncSession) -> None:
    await _add(session, meal_type=MealType.LUNCH, on=_DAY, name="Fennel traybake")

    assert await DailyService(session).recent_meal_names(before=_DAY, days=0) == []
