import json

import httpx
from pydantic import SecretStr
import pytest

from speaches.api_tts_forwarder import ApiTtsForwarder
from speaches.config import ApiBackendConfig
from speaches.utils import APIProxyError


@pytest.fixture
def api_config() -> ApiBackendConfig:
    return ApiBackendConfig(
        base_url="http://tts.example.com/v1",
        api_key=SecretStr("test-api-key"),
        model_id="",
    )


def _make_forwarder(
    config: ApiBackendConfig,
    handler: httpx.MockTransport | None = None,
) -> ApiTtsForwarder:
    forwarder = ApiTtsForwarder(config)
    if handler is not None:
        forwarder._client = httpx.Client(transport=handler, base_url=config.base_url)  # noqa: SLF001
    return forwarder


def _recording_handler() -> tuple[list[httpx.Request], httpx.MockTransport]:
    recorded: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append(request)
        return httpx.Response(200, content=b"audio-data")

    return recorded, httpx.MockTransport(handler)


class TestApiTtsForwarderInit:
    def test_sets_auth_header(self, api_config: ApiBackendConfig) -> None:
        forwarder = ApiTtsForwarder(api_config)
        assert forwarder._client.headers["authorization"] == "Bearer test-api-key"  # noqa: SLF001
        forwarder.close()

    def test_no_auth_header_when_key_empty(self) -> None:
        config = ApiBackendConfig(base_url="http://tts.example.com/v1")
        forwarder = ApiTtsForwarder(config)
        assert "authorization" not in forwarder._client.headers  # noqa: SLF001
        forwarder.close()


class TestApiTtsForwarderSynthesize:
    def test_payload_uses_request_model_when_no_config_model(self) -> None:
        config = ApiBackendConfig(base_url="http://tts.example.com/v1", api_key=SecretStr("key"), model_id="")
        recorded, transport = _recording_handler()
        forwarder = _make_forwarder(config, transport)

        response = forwarder.synthesize(model="request-model", input_text="hello", voice="alloy")
        response.read()
        response.close()

        assert json.loads(recorded[0].content)["model"] == "request-model"
        forwarder.close()

    def test_payload_uses_config_model_when_set(self) -> None:
        config = ApiBackendConfig(
            base_url="http://tts.example.com/v1", api_key=SecretStr("key"), model_id="config-model-override"
        )
        recorded, transport = _recording_handler()
        forwarder = _make_forwarder(config, transport)

        response = forwarder.synthesize(model="request-model", input_text="hello", voice="alloy")
        response.read()
        response.close()

        assert json.loads(recorded[0].content)["model"] == "config-model-override"
        forwarder.close()

    def test_default_stream_format_and_sample_rate_omitted(self) -> None:
        config = ApiBackendConfig(base_url="http://tts.example.com/v1", api_key=SecretStr("key"))
        recorded, transport = _recording_handler()
        forwarder = _make_forwarder(config, transport)

        response = forwarder.synthesize(model="m", input_text="test", voice="v")
        response.read()
        response.close()

        body = json.loads(recorded[0].content)
        assert "stream_format" not in body
        assert "sample_rate" not in body
        forwarder.close()

    def test_non_default_stream_format_included(self) -> None:
        config = ApiBackendConfig(base_url="http://tts.example.com/v1", api_key=SecretStr("key"))
        recorded, transport = _recording_handler()
        forwarder = _make_forwarder(config, transport)

        response = forwarder.synthesize(model="m", input_text="test", voice="v", stream_format="sse", sample_rate=24000)
        response.read()
        response.close()

        body = json.loads(recorded[0].content)
        assert body["stream_format"] == "sse"
        assert body["sample_rate"] == 24000
        forwarder.close()

    def test_connect_error_raises_502(self) -> None:
        transport = httpx.MockTransport(lambda _: (_ for _ in ()).throw(httpx.ConnectError("Connection refused")))
        config = ApiBackendConfig(base_url="http://unreachable.example.com/v1", api_key=SecretStr("key"))
        forwarder = _make_forwarder(config, transport)

        with pytest.raises(APIProxyError) as exc_info:
            forwarder.synthesize(model="m", input_text="test", voice="v")
        assert exc_info.value.status_code == 502
        forwarder.close()

    def test_timeout_raises_504(self) -> None:
        transport = httpx.MockTransport(lambda _: (_ for _ in ()).throw(httpx.ReadTimeout("Read timed out")))
        config = ApiBackendConfig(base_url="http://slow.example.com/v1", api_key=SecretStr("key"))
        forwarder = _make_forwarder(config, transport)

        with pytest.raises(APIProxyError) as exc_info:
            forwarder.synthesize(model="m", input_text="test", voice="v")
        assert exc_info.value.status_code == 504
        forwarder.close()

    def test_http_error_raises_with_status(self) -> None:
        transport = httpx.MockTransport(lambda _: httpx.Response(422, content=b'{"error": "invalid voice"}'))
        config = ApiBackendConfig(base_url="http://tts.example.com/v1", api_key=SecretStr("key"))
        forwarder = _make_forwarder(config, transport)

        with pytest.raises(APIProxyError) as exc_info:
            forwarder.synthesize(model="m", input_text="test", voice="v")
        assert exc_info.value.status_code == 422
        forwarder.close()

    def test_full_payload_fields(self) -> None:
        config = ApiBackendConfig(base_url="http://tts.example.com/v1", api_key=SecretStr("key"))
        recorded, transport = _recording_handler()
        forwarder = _make_forwarder(config, transport)

        response = forwarder.synthesize(
            model="tts-1", input_text="Hello world", voice="nova", response_format="wav", speed=1.5
        )
        response.read()
        response.close()

        assert json.loads(recorded[0].content) == {
            "model": "tts-1",
            "input": "Hello world",
            "voice": "nova",
            "response_format": "wav",
            "speed": 1.5,
        }
        forwarder.close()


class TestApiTtsForwarderClose:
    def test_close_closes_client(self, api_config: ApiBackendConfig) -> None:
        forwarder = ApiTtsForwarder(api_config)
        forwarder.close()
        assert forwarder._client.is_closed  # noqa: SLF001

    def test_close_defers_when_in_flight(self, api_config: ApiBackendConfig) -> None:
        forwarder = ApiTtsForwarder(api_config)
        forwarder.acquire()
        forwarder.close()
        assert not forwarder._client.is_closed  # noqa: SLF001
        assert forwarder._close_pending  # noqa: SLF001

    def test_release_closes_when_pending(self, api_config: ApiBackendConfig) -> None:
        forwarder = ApiTtsForwarder(api_config)
        forwarder.acquire()
        forwarder.close()
        forwarder.release()
        assert forwarder._client.is_closed  # noqa: SLF001

    def test_release_without_pending_does_not_close(self, api_config: ApiBackendConfig) -> None:
        forwarder = ApiTtsForwarder(api_config)
        forwarder.acquire()
        forwarder.release()
        assert not forwarder._client.is_closed  # noqa: SLF001
        forwarder.close()

    def test_multiple_acquire_release(self, api_config: ApiBackendConfig) -> None:
        forwarder = ApiTtsForwarder(api_config)
        forwarder.acquire()
        forwarder.acquire()
        forwarder.close()
        assert not forwarder._client.is_closed  # noqa: SLF001
        forwarder.release()
        assert not forwarder._client.is_closed  # noqa: SLF001
        forwarder.release()
        assert forwarder._client.is_closed  # noqa: SLF001
