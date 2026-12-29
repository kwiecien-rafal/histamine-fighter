"""Unit tests for the meal safety gate, with no database.

``verify_meal`` is a pure function over index readings, so the rules that actually
decide whether a meal is safe are tested here with hand-built lookups, not a seeded
Postgres.
"""

from app.agents.meal_verification import verify_meal
from app.schemas.meal import CautionedIngredient
from app.services.ingredient_lookup import LookupCandidate, LookupResult


def _found(ingredient: str, compatibility: str, notes: str | None = None) -> LookupResult:
    return LookupResult(
        ingredient=ingredient,
        found=True,
        ambiguous=False,
        matched_on="ingredient",
        error=None,
        candidates=[
            LookupCandidate(
                name=ingredient,
                compatibility=compatibility,
                mechanisms=(),
                category=None,
                notes=notes,
            )
        ],
    )


def _mixed(ingredient: str, candidates: list[LookupCandidate]) -> LookupResult:
    return LookupResult(
        ingredient=ingredient,
        found=True,
        ambiguous=True,
        matched_on="ingredient",
        error=None,
        candidates=candidates,
    )


def _missing(ingredient: str) -> LookupResult:
    return LookupResult(
        ingredient=ingredient,
        found=False,
        ambiguous=False,
        matched_on=None,
        error=None,
        candidates=[],
    )


def _errored(ingredient: str) -> LookupResult:
    return LookupResult(
        ingredient=ingredient,
        found=False,
        ambiguous=False,
        matched_on=None,
        error="index lookup failed",
        candidates=[],
    )


def test_all_well_tolerated_is_safe() -> None:
    result = verify_meal([_found("courgette", "well_tolerated")])

    assert result.is_safe
    assert result.blockers == []
    assert result.unverified == []


def test_incompatible_ingredient_blocks() -> None:
    result = verify_meal([_found("parmesan", "incompatible")])

    assert not result.is_safe
    assert result.blockers == [("parmesan", "avoid")]


def test_moderately_compatible_is_cautioned_with_index_note() -> None:
    result = verify_meal(
        [_found("spinach", "moderately_compatible", notes="Small portions, fresh only.")],
    )

    assert result.is_safe
    assert result.blockers == []
    assert result.cautioned == [
        CautionedIngredient(name="spinach", note="Small portions, fresh only.")
    ]


def test_moderately_compatible_without_note_gets_the_default() -> None:
    result = verify_meal([_found("spinach", "moderately_compatible")])

    assert result.cautioned == [CautionedIngredient(name="spinach", note="use in moderation")]


def test_mixed_safe_and_risky_rows_are_cautioned_with_the_risky_note() -> None:
    # Egg yolk safe, egg white a liberator: the depends verdict comes from mixed
    # rows, so the informative note is the risky row's, not a generic default.
    result = verify_meal(
        [
            _mixed(
                "egg",
                [
                    LookupCandidate(
                        name="egg yolk",
                        compatibility="well_tolerated",
                        mechanisms=(),
                        category=None,
                        notes="Yolk is well tolerated.",
                    ),
                    LookupCandidate(
                        name="egg white",
                        compatibility="incompatible",
                        mechanisms=(),
                        category=None,
                        notes="Raw egg white is a liberator.",
                    ),
                ],
            )
        ],
    )

    assert result.is_safe
    assert result.cautioned == [
        CautionedIngredient(name="egg", note="Raw egg white is a liberator.")
    ]


def test_errored_lookup_blocks_as_unverifiable() -> None:
    result = verify_meal([_errored("mystery")])

    assert result.blockers == [("mystery", "unverifiable")]


def test_missing_ingredient_passes_but_is_recorded() -> None:
    result = verify_meal([_found("courgette", "well_tolerated"), _missing("dragon fruit")])

    assert result.is_safe
    assert result.unverified == ["dragon fruit"]


def test_found_but_unrated_is_recorded_not_waved_through() -> None:
    # In the index but with no rating (NULL compatibility surfaces as "unknown"):
    # unknown is not safe, so it joins the unverified list instead of passing silently.
    result = verify_meal([_found("courgette", "well_tolerated"), _found("mystery herb", "unknown")])

    assert result.is_safe
    assert result.blockers == []
    assert result.unverified == ["mystery herb"]
