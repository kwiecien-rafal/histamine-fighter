"""The Google and GitHub sign-in round trip.

A provider vouching for an address counts the same as proving the inbox by magic
link: both converge on the same account upsert and the same httpOnly cookie session.
Both routes answer with redirects, so neither renders a page of its own.
"""

import hashlib
import secrets
from base64 import urlsafe_b64encode
from datetime import timedelta

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from app.config import settings
from app.core.client_ip import client_ip, ip_bucket
from app.core.disposable_domains import is_disposable
from app.core.logging import mask_email
from app.core.ratelimit import auth_rate_limit, limiter
from app.core.security import TokenError, create_purpose_token, decode_purpose_token
from app.core.session_cookie import mint_session
from app.dependencies import (
    get_http_client,
    get_quota_service,
    get_user_service,
)
from app.enums import Role
from app.services.oauth_service import (
    PROVIDERS,
    OAuthError,
    OAuthProvider,
    credentials,
    exchange_code,
    fetch_verified_email,
)
from app.services.quota_service import QuotaExceededError, QuotaService
from app.services.user_service import UserService

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/login/oauth")

OAUTH_STATE_PURPOSE = "oauth_state"
OAUTH_STATE_TTL = timedelta(minutes=10)


def _state_cookie_name(provider: OAuthProvider) -> str:
    """One state cookie per provider, so one tab's attempt cannot clobber another's."""
    return f"hf_oauth_{provider.name}"


def _oauth_provider_or_404(name: str) -> OAuthProvider:
    provider = PROVIDERS.get(name)
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Unknown sign-in provider."
        )
    return provider


def _oauth_redirect_uri(provider: OAuthProvider) -> str:
    """The callback URL registered at the provider."""
    return f"{settings.app_base_url}/login/oauth/{provider.name}/callback"


def _clear_oauth_state_cookie(response: Response, provider: OAuthProvider) -> None:
    """Expire the OAuth state cookie, mirroring the attributes it was set with."""
    response.delete_cookie(
        key=_state_cookie_name(provider),
        path="/login/oauth",
        secure=settings.cookie_secure,
        samesite="lax",
    )


def _login_error_redirect(reason: str, provider: OAuthProvider) -> RedirectResponse:
    """Land a failed OAuth round trip back on the login page, mid-navigation."""
    response = RedirectResponse(
        f"{settings.app_base_url}/login?error={reason}", status_code=status.HTTP_303_SEE_OTHER
    )
    _clear_oauth_state_cookie(response, provider)
    return response


@router.get("/{provider_name}/start", name="web.oauth_start")
@limiter.limit(auth_rate_limit)
async def oauth_start(request: Request, provider_name: str) -> RedirectResponse:
    """Send the browser to the provider's consent screen."""
    provider = _oauth_provider_or_404(provider_name)
    creds = credentials(provider)
    if creds is None:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=f"{provider.name} sign-in is not configured on this deployment.",
        )
    client_id, _ = creds
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": _oauth_redirect_uri(provider),
        "scope": provider.scopes,
        "state": state,
    }
    if provider.uses_pkce:
        challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(
            b"="
        )
        params["code_challenge"] = challenge.decode("ascii")
        params["code_challenge_method"] = "S256"
    url = httpx.URL(provider.auth_url, params=params)
    response = RedirectResponse(str(url), status_code=status.HTTP_302_FOUND)
    # provider:state:verifier, signed. Binding the provider in prevents replaying
    # one provider's state cookie against the other's callback.
    response.set_cookie(
        key=_state_cookie_name(provider),
        value=create_purpose_token(
            OAUTH_STATE_PURPOSE,
            jti=f"{provider.name}:{state}:{verifier}",
            ttl=OAUTH_STATE_TTL,
        ),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/login/oauth",
        max_age=int(OAUTH_STATE_TTL.total_seconds()),
    )
    return response


@router.get("/{provider_name}/callback")
@limiter.limit(auth_rate_limit)
async def oauth_callback(
    request: Request,
    provider_name: str,
    code: str | None = None,
    state: str | None = None,
    http_client: httpx.AsyncClient = Depends(get_http_client),
    user_service: UserService = Depends(get_user_service),
    quota: QuotaService = Depends(get_quota_service),
) -> RedirectResponse:
    """Finish the provider round trip and open the session."""
    provider = _oauth_provider_or_404(provider_name)
    ip = client_ip(request)
    expected = _consume_state_cookie(request, provider)
    if expected is None or state is None or code is None:
        return _login_error_redirect("oauth", provider)
    expected_provider, expected_state, verifier = expected
    if expected_provider != provider.name or not secrets.compare_digest(state, expected_state):
        log.warning("oauth.state_mismatch", provider=provider.name, client=ip)
        return _login_error_redirect("oauth", provider)
    try:
        access_token = await exchange_code(
            http_client,
            provider,
            code=code,
            redirect_uri=_oauth_redirect_uri(provider),
            pkce_verifier=verifier,
        )
        email = await fetch_verified_email(http_client, provider, access_token)
    except OAuthError:
        return _login_error_redirect("oauth", provider)
    user = await user_service.get_by_email(email)
    if user is None:
        # Disposability gates account farming, so it only bars a new signup. An
        # existing account whose domain was later blocklisted must still sign in.
        if is_disposable(email):
            log.info("oauth.disposable_refused", provider=provider.name, client=ip)
            return _login_error_redirect("oauth", provider)
        try:
            await quota.charge_signup(ip_bucket(ip))
        except QuotaExceededError:
            return _login_error_redirect("signup_limit", provider)
        user = await user_service.register_public_user(email, created_from_ip=ip)
    if user.role is Role.ADMIN:
        # Same stance as the magic-link path: the panel is never one OAuth
        # consent away. The coarse flag keeps the refusal indistinguishable.
        log.warning(
            "auth.login.admin_refused",
            provider=provider.name,
            email=mask_email(email),
            client=ip,
        )
        return _login_error_redirect("oauth", provider)
    if not user.is_active:
        log.warning("auth.login.inactive", email=mask_email(email), client=ip)
        return _login_error_redirect("oauth", provider)
    await user_service.record_login(user)
    response = RedirectResponse(
        f"{settings.app_base_url}/login/complete", status_code=status.HTTP_303_SEE_OTHER
    )
    mint_session(response, user)
    _clear_oauth_state_cookie(response, provider)
    # This redirect plants the session cookie, so keep it out of any shared cache,
    # matching the admin login.
    response.headers["Cache-Control"] = "no-store"
    log.info("auth.login.oauth", provider=provider.name, user_id=str(user.id), client=ip)
    return response


def _consume_state_cookie(request: Request, provider: OAuthProvider) -> tuple[str, str, str] | None:
    """Decode the provider's state cookie into (provider, state, verifier), or None."""
    raw = request.cookies.get(_state_cookie_name(provider))
    if raw is None:
        return None
    try:
        jti = decode_purpose_token(raw, expected_purpose=OAUTH_STATE_PURPOSE)
    except TokenError:
        return None
    parts = jti.split(":", 2)
    if len(parts) != 3:
        return None
    return parts[0], parts[1], parts[2]
