from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.application.services.app_config_service import AppConfigService
from app.domain.models.app_config import LLMConfig
from app.interfaces.endpoints import auth_routes
from app.interfaces.endpoints.app_config_routes import get_llm_config, update_llm_config
from app.interfaces.errors.exception_handlers import register_exception_handlers
from core.config import Settings


def test_production_requires_non_default_signing_secret():
    with pytest.raises(ValidationError, match="AUTH_SECRET_KEY"):
        Settings(_env_file=None, env="production", auth_secret_key="change-me-in-production")


def test_production_disables_signup_before_writing_an_account(monkeypatch):
    config = Settings(_env_file=None, env="production", auth_secret_key="x" * 32)
    service = SimpleNamespace(register=AsyncMock())
    app = FastAPI()
    app.include_router(auth_routes.router)
    register_exception_handlers(app)
    app.dependency_overrides[auth_routes.get_auth_service] = lambda: service
    monkeypatch.setattr(auth_routes, "get_settings", lambda: config)

    response = TestClient(app).post("/auth/register", json={"email": "test@example.com", "password": "example-only"})

    assert response.status_code == 403
    assert not config.mcp_stdio_allowed
    service.register.assert_not_awaited()


@pytest.mark.asyncio
async def test_model_settings_never_return_stored_key():
    config = LLMConfig(api_key="test-provider-key")
    service = SimpleNamespace(get_llm_config=AsyncMock(return_value=config), update_llm_config=AsyncMock(return_value=config))

    assert (await get_llm_config(service)).data.api_key == ""
    assert (await update_llm_config(config, service)).data.api_key == ""
    assert config.api_key == "test-provider-key"


def test_unchanged_model_base_url_keeps_saved_key_only_for_same_provider():
    service = AppConfigService(None)
    stored = LLMConfig(base_url="https://model.example.com/v1/", api_key="test-provider-key")
    same = LLMConfig(base_url=stored.base_url)
    other = LLMConfig(base_url="https://different.example.com/v1/")

    assert service._normalize_llm_config(same, stored).api_key == stored.api_key
    assert service._normalize_llm_config(other, stored).api_key == ""
