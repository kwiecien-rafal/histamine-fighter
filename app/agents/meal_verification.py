"""The code-owned safety check for a meal's ingredient list.

A pure function over index readings, so the gate that decides whether a meal is
safe can be unit-tested without a database. An ``avoid`` reading (or one that could
not be read) blocks; a ``depends`` reading (moderately compatible) is *cautioned*,
kept with the index's own moderation note rather than stripped; an ingredient the
index cannot vouch for is *unknown*, not safe, so it passes the automated gate but
is recorded for the admin to clear.

"Cannot vouch for" covers two cases the rest of the app keeps apart from safe: a
name with no index entry, and a name the index lists but never rated (a NULL
compatibility). Both are recorded as unverified rather than waved through.
"""

from dataclasses import dataclass

from app.enums import Compatibility, CompatibilityVerdict, SafetyLevel, TraceReading
from app.schemas.meal import CautionedIngredient
from app.services.ingredient_lookup import LookupResult, grounded_verdict

# The index's guidance when a depends-rated row carries no note of its own.
_DEFAULT_MODERATION_NOTE = "use in moderation"


@dataclass(frozen=True, slots=True)
class MealVerification:
    """The outcome of checking a submitted meal against the curated index."""

    blockers: list[tuple[str, TraceReading]]
    cautioned: list[CautionedIngredient]
    unverified: list[str]

    @property
    def is_safe(self) -> bool:
        return not self.blockers


def verify_meal(lookups: list[LookupResult]) -> MealVerification:
    """Classify each ingredient reading."""
    blockers: list[tuple[str, TraceReading]] = []
    cautioned: list[CautionedIngredient] = []
    unverified: list[str] = []
    for lookup in lookups:
        if lookup.error:
            blockers.append((lookup.ingredient, TraceReading.UNVERIFIABLE))
        elif not _is_rated(lookup):
            # No entry, or an entry the index never rated: unknown, not safe.
            unverified.append(lookup.ingredient)
        else:
            level = grounded_verdict([lookup])
            if level is SafetyLevel.AVOID:
                blockers.append((lookup.ingredient, TraceReading.AVOID))
            elif level is SafetyLevel.DEPENDS:
                cautioned.append(
                    CautionedIngredient(name=lookup.ingredient, note=_moderation_note(lookup))
                )

    return MealVerification(blockers=blockers, cautioned=cautioned, unverified=unverified)


def _moderation_note(lookup: LookupResult) -> str:
    """The index's own guidance for a depends ingredient, best-informed row first."""
    moderate = Compatibility.MODERATELY_COMPATIBLE.value
    safe = Compatibility.WELL_TOLERATED.value
    for candidate in lookup.candidates:
        if candidate.notes and candidate.compatibility == moderate:
            return candidate.notes
    for candidate in lookup.candidates:
        if candidate.notes and candidate.compatibility != safe:
            return candidate.notes
    return _DEFAULT_MODERATION_NOTE


def _is_rated(lookup: LookupResult) -> bool:
    """True when the index has at least one rated reading for the ingredient."""
    return any(
        candidate.compatibility != CompatibilityVerdict.UNKNOWN.value
        for candidate in lookup.candidates
    )
