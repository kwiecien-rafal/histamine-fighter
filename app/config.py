from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The .env lives at the repo root, one level above this package. Resolved absolutely
# so a script started from any working directory still finds it.
ROOT_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"

# Obvious placeholder so local dev and tests boot without a secret. Production
# (PUBLIC_DEPLOYMENT or DEBUG off) is refused while this is still in place (see
# the validator below), so it can never stand in for a real production secret.
DEV_JWT_SIGNING_KEY = "dev-secret-change-me-not-for-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT_ENV_FILE, extra="ignore")

    debug: bool = True

    public_deployment: bool = False

    # Admin auth: signs the JWT issued at /admin/login. Sourced from the
    # environment in production; the dev placeholder is rejected there.
    jwt_signing_key: str = DEV_JWT_SIGNING_KEY
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    # Browser session cookie carrying the admin JWT. Set httpOnly by the route so
    # XSS cannot read it. The Secure/SameSite flags and lifetime come from below.
    session_cookie_name: str = "hf_session"

    # Public user sessions live much longer than the admin's 60 minutes: signing in
    # again via email or OAuth is friction, and a stolen public token only spends
    # the shared-tier quota. Admins keep the short TTL regardless of login method.
    user_session_expire_days: int = Field(default=30, ge=1, le=365)

    # The app's own public address, for links the backend hands to browsers: the
    # magic-link URL in emails and the post-OAuth redirect.
    app_base_url: str = "http://localhost:8000"

    # Magic-link login. Links and their 6-digit codes expire together; the attempt
    # cap bounds online guessing of a code (10^6 space needs far more tries).
    magic_link_ttl_minutes: int = Field(default=15, ge=1, le=120)
    magic_link_max_attempts: int = Field(default=5, ge=1, le=20)

    # Resend transactional email. Unset means dev/self-hosted mode: the magic link
    # is logged instead of sent, so login works with zero external services.
    resend_api_key: str | None = None
    email_from: str = "Histamine Fighter <login@mail.histaminefighter.com>"

    # Cloudflare Turnstile on the magic-link request form. Unset skips verification
    # (dev and self-hosted). The site key is public and is rendered into the sign-in
    # page; the secret key stays server-side and verifies the token the widget issues.
    # Both must be set for the gate to run: the widget cannot render without one, and
    # verification is skipped without the other.
    turnstile_site_key: str | None = None
    turnstile_secret_key: str | None = None

    # OAuth sign-in. A provider with either value unset is disabled (501 at /start),
    # so self-hosters can run without registering OAuth apps.
    google_client_id: str | None = None
    google_client_secret: str | None = None
    github_client_id: str | None = None
    github_client_secret: str | None = None

    # Shared LLM tier: signed-in users ride the operator's OpenAI key, hard-pinned
    # to this model server-side. Client model/key headers are ignored on this tier.
    shared_model: str = "gpt-5.4-mini"

    # Daily ceilings for the shared tier, counted in LLM-backed requests per UTC
    # day. Effective per-user limit is min(user, ip); the global cap bounds total
    # spend however many accounts exist. The signup cap slows account farming.
    shared_user_daily_limit: int = Field(default=20, ge=1)
    shared_ip_daily_limit: int = Field(default=40, ge=1)
    shared_global_daily_limit: int = Field(default=500, ge=1)
    signup_ip_daily_limit: int = Field(default=3, ge=1)

    # Magic-link emails one IP may trigger per UTC day. Bounds inbox bombing and
    # Resend spend when Turnstile is not configured; a hit answers the same uniform
    # 200, silently not sending.
    magic_send_ip_daily_limit: int = Field(default=20, ge=1)

    # Per-IP ceiling on admin credential checks, to blunt brute force.
    auth_rate_limit_per_minute: int = 5

    # Most saved meals one account may hold; an abuse bound on storage, not a
    # product limit a real user should ever meet.
    saved_meals_cap: int = Field(default=200, ge=1)

    # How long cached dish-lookup rows stay valid. Deliberately long: a cached
    # assessment is re-graded against the live index before it is served, so
    # the TTL is garbage collection, not correctness.
    lookup_cache_ttl_days: int = 90

    # Database connection. Default points at the Postgres in docker-compose.
    database_url: str = "postgresql+asyncpg://histamine:histamine@localhost:5432/histamine"

    llm_provider: str = "ollama"

    # Fixed for the whole corpus: stored and query vectors must share one model.
    embedding_backend: str = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"

    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "gpt-oss:20b"

    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    gemini_api_key: str | None = None
    openrouter_api_key: str | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "http://localhost:3000"

    @field_validator(
        "resend_api_key",
        "turnstile_site_key",
        "turnstile_secret_key",
        "google_client_id",
        "google_client_secret",
        "github_client_id",
        "github_client_secret",
        "openai_api_key",
        "anthropic_api_key",
        "gemini_api_key",
        "openrouter_api_key",
        mode="before",
    )
    @classmethod
    def _blank_to_none(cls, value: object) -> object:
        """Treat a blank optional secret as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("app_base_url")
    @classmethod
    def _normalize_app_base_url(cls, value: str) -> str:
        """Fail fast on a malformed origin and drop any trailing slash."""
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("APP_BASE_URL must start with http:// or https://")
        return value

    @property
    def is_production(self) -> bool:
        """Whether this runs as a production deployment."""
        return self.public_deployment or not self.debug

    @property
    def cookie_secure(self) -> bool:
        """Whether the session cookie is restricted to HTTPS."""
        return self.public_deployment

    @property
    def session_cookie_max_age(self) -> int:
        """Session cookie lifetime in seconds, matched to the JWT it carries."""
        return self.access_token_expire_minutes * 60

    @property
    def user_session_cookie_max_age(self) -> int:
        """Public-user session cookie lifetime in seconds, matched to its JWT."""
        return self.user_session_expire_days * 86400

    @model_validator(mode="after")
    def _validate_secret(self) -> "Settings":
        """Require a strong admin secret in production, failing fast at startup."""
        # A blank JWT_SIGNING_KEY is treated as unset so a copied .env.example falls
        # back to the placeholder instead of signing tokens with an empty key.
        if not self.jwt_signing_key.strip():
            self.jwt_signing_key = DEV_JWT_SIGNING_KEY
        if self.is_production and (
            self.jwt_signing_key == DEV_JWT_SIGNING_KEY or len(self.jwt_signing_key) < 32
        ):
            raise ValueError(
                "JWT_SIGNING_KEY must be a strong, non-default value (>=32 chars) in "
                "production (PUBLIC_DEPLOYMENT=true or DEBUG=false)."
            )
        return self


settings = Settings()
