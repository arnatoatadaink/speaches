from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import threading
from typing import TYPE_CHECKING

from speaches.api_tts_forwarder import ApiTtsForwarder
from speaches.config import Config, ConfigOverrides, LangBackendConfig, TtsBackendConfig, resolve_lang_api_config
from speaches.executors.shared.base_model_manager import check_rocm_ort_providers
from speaches.executors.shared.registry import ExecutorRegistry

if TYPE_CHECKING:
    from openai.resources.chat.completions import AsyncCompletions

from pydantic import SecretStr

logger = logging.getLogger(__name__)


def _secret_serializer(obj: object) -> str:
    if isinstance(obj, SecretStr):
        return obj.get_secret_value()
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")


def _default_overrides_path() -> Path:
    xdg_config = os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))
    return Path(xdg_config) / "speaches" / "config_overrides.json"


class ConfigManager:
    def __init__(self, base_config: Config, *, overrides_path: Path | None = None) -> None:
        self._base_config = self._apply_ort_environment_checks(base_config)
        self._overrides_path = overrides_path or _default_overrides_path()
        self._overrides = self._load_overrides()
        self._effective: Config = self._overrides.merge_into(self._base_config)
        self._executor_registry = ExecutorRegistry(self._effective)
        self._lock = threading.Lock()
        self._completion_client: AsyncCompletions | None = None
        self._api_tts_forwarder: ApiTtsForwarder | None = None

    @staticmethod
    def _apply_ort_environment_checks(config: Config) -> Config:
        updated_ort_opts = check_rocm_ort_providers(config.unstable_ort_opts)
        if updated_ort_opts is not config.unstable_ort_opts:
            return config.model_copy(update={"unstable_ort_opts": updated_ort_opts})
        return config

    @property
    def overrides(self) -> ConfigOverrides:
        return self._overrides

    @property
    def base_config(self) -> Config:
        return self._base_config

    @property
    def effective_config(self) -> Config:
        return self._effective

    @property
    def executor_registry(self) -> ExecutorRegistry:
        return self._executor_registry

    @property
    def completion_client(self) -> AsyncCompletions:
        if self._completion_client is None:
            with self._lock:
                if self._completion_client is None:
                    self._completion_client = self._build_completion_client()
        return self._completion_client

    @property
    def api_tts_forwarder(self) -> ApiTtsForwarder:
        if self._api_tts_forwarder is None:
            with self._lock:
                if self._api_tts_forwarder is None:
                    self._api_tts_forwarder = self._build_api_tts_forwarder()
        return self._api_tts_forwarder

    def acquire_api_tts_forwarder(self) -> ApiTtsForwarder:
        with self._lock:
            if self._api_tts_forwarder is None:
                self._api_tts_forwarder = self._build_api_tts_forwarder()
            self._api_tts_forwarder.acquire()
            return self._api_tts_forwarder

    def _apply_overrides_locked(self, overrides: ConfigOverrides) -> None:
        self._overrides = overrides
        self._effective = overrides.merge_into(self._base_config)

    def _rebuild_tts_resources(self) -> None:
        self._executor_registry.rebuild_tts(self._effective)
        old_forwarder = self._api_tts_forwarder
        self._api_tts_forwarder = self._build_api_tts_forwarder()
        if old_forwarder is not None:
            old_forwarder.close()

    def _rebuild_lang_resources(self) -> None:
        self._completion_client = self._build_completion_client()

    def update_overrides(self, overrides: ConfigOverrides) -> None:
        with self._lock:
            self._apply_overrides_locked(overrides)
            self._rebuild_tts_resources()
            self._rebuild_lang_resources()
            self._save_overrides()

    def update_tts_backend(self, tts_backend: TtsBackendConfig) -> None:
        with self._lock:
            new_overrides = self._overrides.model_copy(update={"tts_backend": tts_backend})
            self._apply_overrides_locked(new_overrides)
            self._rebuild_tts_resources()
            self._save_overrides()

    def update_lang_backend(self, lang_backend: LangBackendConfig) -> None:
        with self._lock:
            new_overrides = self._overrides.model_copy(update={"lang_backend": lang_backend})
            self._apply_overrides_locked(new_overrides)
            self._rebuild_lang_resources()
            self._save_overrides()

    def _build_completion_client(self) -> AsyncCompletions:
        from openai import AsyncOpenAI

        lang_api = resolve_lang_api_config(self._effective)
        oai_client = AsyncOpenAI(
            base_url=lang_api.base_url,
            api_key=lang_api.api_key.get_secret_value(),
            max_retries=0,
        )
        return oai_client.chat.completions

    def _build_api_tts_forwarder(self) -> ApiTtsForwarder:
        return ApiTtsForwarder(self._effective.tts_backend.api)

    def _load_overrides(self) -> ConfigOverrides:
        if self._overrides_path.exists():
            try:
                data = json.loads(self._overrides_path.read_text())
                overrides = ConfigOverrides.model_validate(data)
                logger.info(f"Loaded config overrides from {self._overrides_path}")
                return overrides
            except Exception:
                logger.exception(f"Failed to load config overrides from {self._overrides_path}, using defaults")
        return ConfigOverrides()

    def _save_overrides(self) -> None:
        try:
            self._overrides_path.parent.mkdir(parents=True, exist_ok=True)
            data = self._overrides.model_dump(exclude_none=True)
            self._overrides_path.write_text(json.dumps(data, default=_secret_serializer, indent=2))
        except Exception:
            logger.exception(f"Failed to save config overrides to {self._overrides_path}")


_config_manager: ConfigManager | None = None
_config_manager_lock = threading.Lock()


def get_config_manager() -> ConfigManager:
    global _config_manager  # noqa: PLW0603
    if _config_manager is not None:
        return _config_manager
    with _config_manager_lock:
        if _config_manager is None:
            _config_manager = ConfigManager(Config())
        return _config_manager
