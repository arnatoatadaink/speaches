from collections.abc import AsyncGenerator

from httpx import AsyncClient
from pydantic import SecretStr
import pytest
import pytest_asyncio

from speaches.config import Config
from tests.conftest import AclientFactory


@pytest_asyncio.fixture()
async def aclient_with_factory(aclient_factory: AclientFactory) -> AsyncGenerator[AsyncClient]:
    async with aclient_factory() as aclient:
        yield aclient


@pytest.mark.asyncio
class TestGetEffectiveConfig:
    async def test_returns_config(self, aclient_with_factory: AsyncClient) -> None:
        response = await aclient_with_factory.get("/v1/config")
        assert response.status_code == 200
        data = response.json()
        assert "tts_backend" in data
        assert "lang_backend" in data
        assert "stt_backend" in data

    async def test_secrets_are_masked(self, aclient_factory: AclientFactory) -> None:
        config = Config(
            stt_model_ttl=0,
            tts_model_ttl=0,
            vad_model_ttl=0,
            enable_ui=False,
            api_key=SecretStr("super-secret-key"),
        )
        async with aclient_factory(config) as aclient:
            response = await aclient.get(
                "/v1/config",
                headers={"Authorization": "Bearer super-secret-key"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["api_key"] != "super-secret-key"
            assert "**" in data["api_key"]


@pytest.mark.asyncio
class TestUpdateTtsBackend:
    async def test_switch_to_api(self, aclient_with_factory: AsyncClient) -> None:
        response = await aclient_with_factory.put(
            "/v1/config/tts-backend",
            json={
                "backend": "api",
                "api": {
                    "base_url": "http://remote-tts.example.com/v1",
                    "api_key": "tts-key",
                    "model_id": "tts-model",
                },
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["tts_backend"]["backend"] == "api"
        assert data["tts_backend"]["api"]["base_url"] == "http://remote-tts.example.com/v1"

    async def test_switch_back_to_local(self, aclient_with_factory: AsyncClient) -> None:
        await aclient_with_factory.put(
            "/v1/config/tts-backend",
            json={"backend": "api", "api": {"base_url": "http://remote.example.com/v1"}},
        )
        response = await aclient_with_factory.put(
            "/v1/config/tts-backend",
            json={"backend": "local"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["tts_backend"]["backend"] == "local"

    async def test_invalid_backend_rejected(self, aclient_with_factory: AsyncClient) -> None:
        response = await aclient_with_factory.put(
            "/v1/config/tts-backend",
            json={"backend": "invalid"},
        )
        assert response.status_code == 422

    async def test_get_reflects_update(self, aclient_with_factory: AsyncClient) -> None:
        await aclient_with_factory.put(
            "/v1/config/tts-backend",
            json={
                "backend": "api",
                "api": {"base_url": "http://check.example.com/v1"},
            },
        )
        response = await aclient_with_factory.get("/v1/config")
        assert response.status_code == 200
        data = response.json()
        assert data["tts_backend"]["backend"] == "api"
        assert data["tts_backend"]["api"]["base_url"] == "http://check.example.com/v1"


@pytest.mark.asyncio
class TestUpdateLangBackend:
    async def test_update_lang_api_settings(self, aclient_with_factory: AsyncClient) -> None:
        response = await aclient_with_factory.put(
            "/v1/config/lang-backend",
            json={
                "backend": "api",
                "api": {
                    "base_url": "http://llm-api.example.com/v1",
                    "api_key": "llm-key",
                    "model_id": "gpt-4",
                },
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["lang_backend"]["api"]["base_url"] == "http://llm-api.example.com/v1"

    async def test_invalid_backend_type_rejected(self, aclient_with_factory: AsyncClient) -> None:
        response = await aclient_with_factory.put(
            "/v1/config/lang-backend",
            json={"backend": "local"},
        )
        assert response.status_code == 422

    async def test_get_reflects_lang_update(self, aclient_with_factory: AsyncClient) -> None:
        await aclient_with_factory.put(
            "/v1/config/lang-backend",
            json={
                "backend": "api",
                "api": {"base_url": "http://new-llm.example.com/v1"},
            },
        )
        response = await aclient_with_factory.get("/v1/config")
        assert response.status_code == 200
        data = response.json()
        assert data["lang_backend"]["api"]["base_url"] == "http://new-llm.example.com/v1"


@pytest.mark.asyncio
class TestConfigWithAuth:
    async def test_config_requires_auth_when_api_key_set(self, aclient_factory: AclientFactory) -> None:
        config = Config(
            stt_model_ttl=0,
            tts_model_ttl=0,
            vad_model_ttl=0,
            enable_ui=False,
            api_key=SecretStr("my-api-key"),
        )
        async with aclient_factory(config) as aclient:
            response = await aclient.get("/v1/config")
            assert response.status_code == 403

    async def test_config_accessible_with_valid_key(self, aclient_factory: AclientFactory) -> None:
        config = Config(
            stt_model_ttl=0,
            tts_model_ttl=0,
            vad_model_ttl=0,
            enable_ui=False,
            api_key=SecretStr("my-api-key"),
        )
        async with aclient_factory(config) as aclient:
            response = await aclient.get(
                "/v1/config",
                headers={"Authorization": "Bearer my-api-key"},
            )
            assert response.status_code == 200
