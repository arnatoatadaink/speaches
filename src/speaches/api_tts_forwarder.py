from collections.abc import Generator
from datetime import UTC, datetime
import logging
import threading
from typing import Any

import httpx

from speaches.config import ApiBackendConfig
from speaches.utils import APIProxyError

logger = logging.getLogger(__name__)


def iter_response_bytes(response: httpx.Response) -> Generator[bytes]:
    try:
        yield from response.iter_bytes()
    finally:
        response.close()


class ApiTtsForwarder:
    def __init__(self, config: ApiBackendConfig) -> None:
        self._config = config
        api_key = config.api_key.get_secret_value()
        headers: dict[str, str] = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.Client(
            base_url=config.base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout=300.0, connect=10.0),
        )
        self._ref_lock = threading.Lock()
        self._in_flight = 0
        self._close_pending = False

    def synthesize(
        self,
        *,
        model: str,
        input_text: str,
        voice: str,
        response_format: str = "mp3",
        speed: float = 1.0,
        stream_format: str = "audio",
        sample_rate: int | None = None,
    ) -> httpx.Response:
        model_id = self._config.model_id if self._config.model_id else model
        payload: dict[str, Any] = {
            "model": model_id,
            "input": input_text,
            "voice": voice,
            "response_format": response_format,
            "speed": speed,
        }
        # stream_format/sample_rate are speaches-specific extensions; only include
        # when non-default to maximize compatibility with plain OpenAI-compatible APIs
        if stream_format != "audio":
            payload["stream_format"] = stream_format
        if sample_rate is not None:
            payload["sample_rate"] = sample_rate

        try:
            response = self._client.send(
                self._client.build_request("POST", "/audio/speech", json=payload),
                stream=True,
            )
        except httpx.ConnectError as e:
            raise APIProxyError(
                f"Failed to connect to TTS API backend at {self._config.base_url}",
                status_code=502,
                hint="Verify the TTS backend URL is correct and the service is running.",
                suggestions=[
                    "Check that TTS_BACKEND__API__BASE_URL is set to a reachable endpoint.",
                    "Verify the remote TTS service is running.",
                ],
                debug={
                    "base_url": self._config.base_url,
                    "exception_type": type(e).__name__,
                    "exception_message": str(e),
                    "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                },
            ) from e
        except httpx.TimeoutException as e:
            raise APIProxyError(
                "TTS API backend request timed out",
                status_code=504,
                hint="The remote TTS service did not respond in time.",
                suggestions=[
                    "Check that the TTS backend service is responsive.",
                    "Consider increasing the timeout if generating long audio.",
                ],
                debug={
                    "base_url": self._config.base_url,
                    "exception_type": type(e).__name__,
                    "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                },
            ) from e

        if response.status_code >= 400:
            error_body = response.read()
            response.close()
            raise APIProxyError(
                f"TTS API backend returned HTTP {response.status_code}",
                status_code=response.status_code,
                hint="The remote TTS service rejected the request.",
                suggestions=[
                    "Verify the model, voice, and other parameters are supported by the remote TTS API.",
                    "Check the TTS backend API key is valid.",
                ],
                debug={
                    "base_url": self._config.base_url,
                    "http_status": response.status_code,
                    "response_body": error_body.decode(errors="replace")[:2000],
                    "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                },
            )

        return response

    def acquire(self) -> None:
        with self._ref_lock:
            self._in_flight += 1

    def release(self) -> None:
        with self._ref_lock:
            self._in_flight -= 1
            if self._close_pending and self._in_flight == 0:
                self._client.close()

    def close(self) -> None:
        with self._ref_lock:
            if self._in_flight > 0:
                self._close_pending = True
            else:
                self._client.close()
