"""Session cookie helpers for the admin panel.

One place owns the cookie attributes so the login and the logout stay in agreement on
name, path, and flags.
"""

from fastapi import Response

from app.config import settings


def set_session_cookie(response: Response, token: str, *, max_age: int) -> None:
    """Plant the session token in an httpOnly cookie."""
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
        max_age=max_age,
    )


def clear_session_cookie(response: Response) -> None:
    """Expire the session cookie, mirroring the attributes it was set with."""
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        secure=settings.cookie_secure,
        samesite="lax",
    )
