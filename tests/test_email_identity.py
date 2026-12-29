"""normalize_email: the account identity."""

import pytest

from app.models.user import normalize_email


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Gerald@Example.COM ", "gerald@example.com"),
        ("gerald+news@example.com", "gerald@example.com"),
        ("gerald+a+b@example.com", "gerald@example.com"),
        # Dots are meaningful on most providers; only the plus-tag collapses.
        ("first.last@example.com", "first.last@example.com"),
        # A local part that is nothing but a tag stays whole rather than emptying.
        ("+tag@example.com", "+tag@example.com"),
        ("no-at-sign", "no-at-sign"),
    ],
)
def test_normalize_email(raw: str, expected: str) -> None:
    assert normalize_email(raw) == expected
