"""The LLM layer's domain errors must surface as HTTP status codes at the boundary."""

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.llm.errors import (
    LLMConfigError,
    LLMInvocationError,
    LLMRejectedError,
    ProviderNotAvailableError,
)


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (LLMConfigError("no such provider"), 400),
        (ProviderNotAvailableError("not wired up yet"), 501),
        (LLMRejectedError("the provider would not run that model"), 400),
        (LLMInvocationError("the model would not answer"), 502),
    ],
)
async def test_a_domain_error_maps_to_its_status(
    test_app: FastAPI, client: AsyncClient, failure: Exception, status: int
) -> None:
    """A refusal is the caller's model or key (400); anything else is upstream (502)."""

    @test_app.get("/failing")
    async def failing() -> None:
        raise failure

    response = await client.get("/failing")

    assert response.status_code == status
    assert response.json() == {"detail": str(failure)}
