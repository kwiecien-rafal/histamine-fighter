"""User account lookup, authentication, and creation.

The auth side of the account gate: find a user by id or email, verify an admin
password, and create or reset admins for the ``create_admin`` CLI. No HTTP
concerns and no commits (the session/route layer owns the transaction).
"""

import asyncio
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password, verify_password
from app.enums import Role
from app.models.user import User, normalize_email
from app.schemas.admin import AdminLoginRequest

log = structlog.get_logger(__name__)

# A valid bcrypt hash no password is expected to match. Verifying against it when
# the email is unknown keeps login's timing roughly constant, so a response time
# cannot reveal whether an account exists.
_DUMMY_HASH = "$2b$12$crB67Aj6UoOU7YdzxnSk7uC/vEzUlAJ6c1gbsBgoWkOLWHbmaBPQ."


class InvalidCredentials(Exception):
    """The single refusal for any failed admin password login.

    Identical for a wrong password, an unknown email, and a disabled account, so the
    answer never reveals which of those it was. The API boundary maps this to 401.
    """


class UserService:
    """Reads and writes user accounts. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, user_id: UUID) -> User | None:
        """Return the account for an id, or None if there is no match."""
        return await self._session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        """Return the account for an email, or None if there is no match."""
        stmt = select(User).where(User.email == normalize_email(email))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def authenticate_admin(self, payload: AdminLoginRequest, *, ip: str) -> User:
        """Verify admin credentials and return the account; the caller opens the session."""
        user = await self.authenticate(payload.email, payload.password)
        if user is None:
            # Log the attempted email and source IP so brute force is visible. The
            # password is never logged.
            log.warning("admin.login.failed", email=payload.email, client=ip)
            raise InvalidCredentials("Incorrect email or password.")
        if not user.is_active:
            # Correct credentials on a disabled account. Logged on its own event for the
            # operator, but answered identically so a session never opens and the
            # answer cannot confirm the account exists.
            log.warning("admin.login.inactive", email=user.email, client=ip)
            raise InvalidCredentials("Incorrect email or password.")
        log.info("admin.login.success", email=user.email, client=ip)
        return user

    async def authenticate(self, email: str, password: str) -> User | None:
        """Return the account when the password matches, else None."""
        user = await self.get_by_email(email)
        if user is None or user.password_hash is None:
            await asyncio.to_thread(verify_password, password, _DUMMY_HASH)
            return None
        if not await asyncio.to_thread(verify_password, password, user.password_hash):
            return None
        return user

    async def create_or_update(self, email: str, password: str) -> tuple[User, bool]:
        """Create an admin account, or reset an existing account's password."""
        password_hash = await asyncio.to_thread(hash_password, password)
        user = await self.get_by_email(email)
        if user is None:
            user = User(email=email, password_hash=password_hash, role=Role.ADMIN)
            self._session.add(user)
            log.info("admin.created", email=user.email)
            return user, True
        user.password_hash = password_hash
        user.token_version += 1
        user.role = Role.ADMIN
        log.info("admin.password_reset", email=user.email)
        return user, False

    async def set_active(self, email: str, *, active: bool) -> User | None:
        """Enable or disable an account, or return None if the email is unknown."""
        user = await self.get_by_email(email)
        if user is None:
            return None
        user.is_active = active
        log.info("admin.active_changed", email=user.email, active=active)
        return user
