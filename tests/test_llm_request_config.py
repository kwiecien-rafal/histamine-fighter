"""The visitor's own provider headers, and the gate that keeps the server's keys out of reach."""

import pytest
from fastapi import Depends, FastAPI, Request
from httpx import AsyncClient

from app.config import settings
from app.dependencies import build_dish_lookup_agent, build_recipe_agent
from app.llm.config import LLMRequestConfig


def _request(headers: dict[str, str]) -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/probe",
        "headers": [(name.lower().encode(), value.encode()) for name, value in headers.items()],
        "query_string": b"",
        "client": ("203.0.113.7", 1234),
        "server": ("test", 80),
        "scheme": "http",
    }
    return Request(scope)


async def test_byo_headers_pass_through_untouched() -> None:
    request = _request(
        {"X-LLM-Provider": "openai", "X-LLM-Model": "gpt-9", "X-LLM-API-Key": "sk-own"}
    )

    config = LLMRequestConfig.from_headers(request)

    assert config.provider == "openai"
    assert config.model == "gpt-9"
    assert config.api_key == "sk-own"


@pytest.fixture
def probe_route(test_app: FastAPI) -> None:
    """Mount one route behind each of the app's own agent builders."""

    @test_app.post("/probe/dish-lookup", dependencies=[Depends(build_dish_lookup_agent)])
    async def probe_dish_lookup() -> None:
        """Answer only once a dish-lookup agent could be built."""

    @test_app.post("/probe/recipe", dependencies=[Depends(build_recipe_agent)])
    async def probe_recipe() -> None:
        """Answer only once a recipe agent could be built."""


@pytest.mark.usefixtures("probe_route")
@pytest.mark.parametrize("path", ["/probe/dish-lookup", "/probe/recipe"])
async def test_bare_openai_never_falls_back_to_the_server_key_on_public_deployment(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Naming a provider with no key of your own is a clean 400, never a charge to the server's."""
    monkeypatch.setattr(settings, "public_deployment", True)
    monkeypatch.setattr(settings, "openai_api_key", "sk-server")

    resp = await client.post(path, headers={"X-LLM-Provider": "openai"})

    assert resp.status_code == 400
    assert "API key required" in resp.json()["detail"]
