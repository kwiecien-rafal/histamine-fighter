from pathlib import Path

from pydantic import field_validator, model_validator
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

    # Per-IP ceiling on admin credential checks, to blunt brute force.
    auth_rate_limit_per_minute: int = 5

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
