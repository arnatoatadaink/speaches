import json
from pathlib import Path
from unittest.mock import patch

from pydantic import SecretStr
import pytest

from speaches.config import (
    ApiBackendConfig,
    Config,
    ConfigOverrides,
    LangBackendConfig,
    TtsBackendConfig,
)
from speaches.config_manager import ConfigManager, _secret_serializer


@pytest.fixture
def base_config() -> Config:
    return Config(
        stt_model_ttl=0,
        tts_model_ttl=0,
        vad_model_ttl=0,
        enable_ui=False,
    )


@pytest.fixture
def config_manager(base_config: Config, tmp_path: Path) -> ConfigManager:
    overrides_path = tmp_path / "config_overrides.json"
    with patch("speaches.executors.shared.base_model_manager.check_rocm_ort_providers", side_effect=lambda x: x):
        return ConfigManager(base_config, overrides_path=overrides_path)


class TestSecretSerializer:
    def test_serializes_secret_str(self) -> None:
        secret = SecretStr("my-secret")
        assert _secret_serializer(secret) == "my-secret"

    def test_raises_for_non_secret(self) -> None:
        with pytest.raises(TypeError, match="not JSON serializable"):
            _secret_serializer(42)


class TestConfigManagerInit:
    def test_effective_config_matches_base_without_overrides(self, config_manager: ConfigManager) -> None:
        assert config_manager.effective_config.tts_backend.backend == "local"
        assert config_manager.effective_config.lang_backend.backend == "api"

    def test_loads_overrides_from_file(self, base_config: Config, tmp_path: Path) -> None:
        overrides_path = tmp_path / "config_overrides.json"
        overrides_data = {
            "tts_backend": {
                "backend": "api",
                "api": {"base_url": "http://saved-tts.example.com/v1", "api_key": "saved-key"},
            }
        }
        overrides_path.write_text(json.dumps(overrides_data))

        with patch("speaches.executors.shared.base_model_manager.check_rocm_ort_providers", side_effect=lambda x: x):
            cm = ConfigManager(base_config, overrides_path=overrides_path)
        assert cm.effective_config.tts_backend.backend == "api"
        assert cm.effective_config.tts_backend.api.base_url == "http://saved-tts.example.com/v1"

    def test_handles_corrupt_overrides_file(self, base_config: Config, tmp_path: Path) -> None:
        overrides_path = tmp_path / "config_overrides.json"
        overrides_path.write_text("not valid json {{{")

        with patch("speaches.executors.shared.base_model_manager.check_rocm_ort_providers", side_effect=lambda x: x):
            cm = ConfigManager(base_config, overrides_path=overrides_path)
        assert cm.effective_config.tts_backend.backend == "local"


class TestConfigManagerUpdateOverrides:
    def test_update_overrides_changes_effective_config(self, config_manager: ConfigManager) -> None:
        new_overrides = ConfigOverrides(
            tts_backend=TtsBackendConfig(
                backend="api",
                api=ApiBackendConfig(base_url="http://new-tts.example.com/v1"),
            )
        )
        config_manager.update_overrides(new_overrides)
        assert config_manager.effective_config.tts_backend.backend == "api"
        assert config_manager.effective_config.tts_backend.api.base_url == "http://new-tts.example.com/v1"

    def test_update_overrides_persists_to_file(self, config_manager: ConfigManager) -> None:
        new_overrides = ConfigOverrides(
            tts_backend=TtsBackendConfig(
                backend="api",
                api=ApiBackendConfig(
                    base_url="http://persisted.example.com/v1",
                    api_key=SecretStr("persisted-key"),
                ),
            )
        )
        config_manager.update_overrides(new_overrides)

        saved_data = json.loads(config_manager._overrides_path.read_text())  # noqa: SLF001
        assert saved_data["tts_backend"]["backend"] == "api"
        assert saved_data["tts_backend"]["api"]["base_url"] == "http://persisted.example.com/v1"
        assert saved_data["tts_backend"]["api"]["api_key"] == "persisted-key"

    def test_update_overrides_closes_old_forwarder(self, config_manager: ConfigManager) -> None:
        _ = config_manager.api_tts_forwarder
        old_forwarder = config_manager._api_tts_forwarder  # noqa: SLF001
        assert old_forwarder is not None

        new_overrides = ConfigOverrides(
            tts_backend=TtsBackendConfig(
                backend="api",
                api=ApiBackendConfig(base_url="http://new.example.com/v1"),
            )
        )
        config_manager.update_overrides(new_overrides)
        assert config_manager._api_tts_forwarder is not old_forwarder  # noqa: SLF001
        assert old_forwarder._client.is_closed  # noqa: SLF001

    def test_update_overrides_defers_close_when_in_flight(self, config_manager: ConfigManager) -> None:
        forwarder = config_manager.acquire_api_tts_forwarder()

        new_overrides = ConfigOverrides(
            tts_backend=TtsBackendConfig(
                backend="api",
                api=ApiBackendConfig(base_url="http://new.example.com/v1"),
            )
        )
        config_manager.update_overrides(new_overrides)
        assert not forwarder._client.is_closed  # noqa: SLF001
        assert forwarder._close_pending  # noqa: SLF001

        forwarder.release()
        assert forwarder._client.is_closed  # noqa: SLF001

    def test_update_preserves_base_config(self, config_manager: ConfigManager, base_config: Config) -> None:
        new_overrides = ConfigOverrides(
            tts_backend=TtsBackendConfig(
                backend="api",
                api=ApiBackendConfig(base_url="http://tts-api.example.com"),
            ),
        )
        config_manager.update_overrides(new_overrides)
        assert config_manager.base_config.tts_backend.backend == "local"
        assert config_manager.base_config is base_config


class TestConfigManagerFieldLevelUpdates:
    def test_update_tts_backend_preserves_lang_override(self, config_manager: ConfigManager) -> None:
        lang = LangBackendConfig(
            api=ApiBackendConfig(base_url="http://lang.example.com/v1"),
        )
        config_manager.update_lang_backend(lang)
        assert config_manager.effective_config.lang_backend.api.base_url == "http://lang.example.com/v1"

        tts = TtsBackendConfig(backend="api", api=ApiBackendConfig(base_url="http://tts.example.com/v1"))
        config_manager.update_tts_backend(tts)

        assert config_manager.effective_config.tts_backend.backend == "api"
        assert config_manager.effective_config.lang_backend.api.base_url == "http://lang.example.com/v1"

    def test_update_lang_backend_preserves_tts_override(self, config_manager: ConfigManager) -> None:
        tts = TtsBackendConfig(backend="api", api=ApiBackendConfig(base_url="http://tts.example.com/v1"))
        config_manager.update_tts_backend(tts)
        assert config_manager.effective_config.tts_backend.backend == "api"

        lang = LangBackendConfig(
            api=ApiBackendConfig(base_url="http://lang.example.com/v1"),
        )
        config_manager.update_lang_backend(lang)

        assert config_manager.effective_config.tts_backend.backend == "api"
        assert config_manager.effective_config.tts_backend.api.base_url == "http://tts.example.com/v1"
        assert config_manager.effective_config.lang_backend.api.base_url == "http://lang.example.com/v1"

    def test_update_tts_backend_persists(self, config_manager: ConfigManager) -> None:
        tts = TtsBackendConfig(backend="api", api=ApiBackendConfig(base_url="http://tts.example.com/v1"))
        config_manager.update_tts_backend(tts)

        saved_data = json.loads(config_manager._overrides_path.read_text())  # noqa: SLF001
        assert saved_data["tts_backend"]["backend"] == "api"


class TestConfigManagerOverridesRoundTrip:
    def test_save_and_load_roundtrip(self, base_config: Config, tmp_path: Path) -> None:
        overrides_path = tmp_path / "config_overrides.json"

        with patch("speaches.executors.shared.base_model_manager.check_rocm_ort_providers", side_effect=lambda x: x):
            cm = ConfigManager(base_config, overrides_path=overrides_path)

        overrides = ConfigOverrides(
            tts_backend=TtsBackendConfig(
                backend="api",
                api=ApiBackendConfig(
                    base_url="http://roundtrip.example.com/v1",
                    api_key=SecretStr("roundtrip-secret"),
                    model_id="tts-model-1",
                ),
            ),
            lang_backend=LangBackendConfig(
                api=ApiBackendConfig(
                    base_url="http://lang-roundtrip.example.com/v1",
                    api_key=SecretStr("lang-secret"),
                ),
            ),
        )
        cm.update_overrides(overrides)

        with patch("speaches.executors.shared.base_model_manager.check_rocm_ort_providers", side_effect=lambda x: x):
            cm2 = ConfigManager(base_config, overrides_path=overrides_path)
        assert cm2.effective_config.tts_backend.backend == "api"
        assert cm2.effective_config.tts_backend.api.base_url == "http://roundtrip.example.com/v1"
        assert cm2.effective_config.tts_backend.api.api_key.get_secret_value() == "roundtrip-secret"
        assert cm2.effective_config.tts_backend.api.model_id == "tts-model-1"
        assert cm2.effective_config.lang_backend.api.base_url == "http://lang-roundtrip.example.com/v1"


class TestConfigManagerLazyProperties:
    def test_completion_client_created_on_access(self, config_manager: ConfigManager) -> None:
        assert config_manager._completion_client is None  # noqa: SLF001
        _ = config_manager.completion_client
        assert config_manager._completion_client is not None  # noqa: SLF001

    def test_api_tts_forwarder_created_on_access(self, config_manager: ConfigManager) -> None:
        assert config_manager._api_tts_forwarder is None  # noqa: SLF001
        _ = config_manager.api_tts_forwarder
        assert config_manager._api_tts_forwarder is not None  # noqa: SLF001
