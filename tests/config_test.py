import logging

from pydantic import SecretStr, ValidationError
import pytest

from speaches.config import (
    ApiBackendConfig,
    Config,
    ConfigOverrides,
    LangBackendConfig,
    SttBackendConfig,
    TtsBackendConfig,
    resolve_lang_api_config,
)


class TestSttBackendConfig:
    def test_default_is_local(self) -> None:
        config = SttBackendConfig()
        assert config.backend == "local"

    def test_explicit_local_accepted(self) -> None:
        config = SttBackendConfig(backend="local")
        assert config.backend == "local"

    def test_api_backend_rejected(self) -> None:
        with pytest.raises(ValidationError, match="STT backend must be 'local'"):
            SttBackendConfig(backend="api")  # type: ignore[arg-type]

    def test_unknown_backend_rejected(self) -> None:
        with pytest.raises(ValidationError, match="STT backend must be 'local'"):
            SttBackendConfig(backend="remote")  # type: ignore[arg-type]

    def test_from_dict_api_rejected(self) -> None:
        with pytest.raises(ValidationError, match="STT backend must be 'local'"):
            SttBackendConfig.model_validate({"backend": "api"})


class TestTtsBackendConfig:
    def test_default_is_local(self) -> None:
        config = TtsBackendConfig()
        assert config.backend == "local"
        assert config.api.base_url == ""
        assert config.api.api_key.get_secret_value() == ""

    def test_api_backend_accepted(self) -> None:
        config = TtsBackendConfig(
            backend="api",
            api=ApiBackendConfig(base_url="http://example.com/v1", api_key=SecretStr("test-key")),
        )
        assert config.backend == "api"
        assert config.api.base_url == "http://example.com/v1"

    def test_invalid_backend_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TtsBackendConfig(backend="remote")  # type: ignore[arg-type]


class TestLangBackendConfig:
    def test_default_is_api(self) -> None:
        config = LangBackendConfig()
        assert config.backend == "api"
        assert config.api.base_url == "http://localhost:11434/v1"

    def test_invalid_backend_rejected(self) -> None:
        with pytest.raises(ValidationError):
            LangBackendConfig(backend="local")  # type: ignore[arg-type]


class TestConfigOverrides:
    @pytest.fixture
    def base_config(self) -> Config:
        return Config(
            stt_model_ttl=0,
            tts_model_ttl=0,
            vad_model_ttl=0,
            enable_ui=False,
        )

    def test_merge_no_overrides(self, base_config: Config) -> None:
        overrides = ConfigOverrides()
        merged = overrides.merge_into(base_config)
        assert merged.tts_backend.backend == base_config.tts_backend.backend
        assert merged.lang_backend.api.base_url == base_config.lang_backend.api.base_url

    def test_merge_tts_override(self, base_config: Config) -> None:
        new_tts = TtsBackendConfig(
            backend="api",
            api=ApiBackendConfig(base_url="http://tts-api.example.com/v1"),
        )
        overrides = ConfigOverrides(tts_backend=new_tts)
        merged = overrides.merge_into(base_config)
        assert merged.tts_backend.backend == "api"
        assert merged.tts_backend.api.base_url == "http://tts-api.example.com/v1"
        assert merged.lang_backend.api.base_url == base_config.lang_backend.api.base_url

    def test_merge_lang_override(self, base_config: Config) -> None:
        new_lang = LangBackendConfig(
            api=ApiBackendConfig(base_url="http://lang-api.example.com/v1"),
        )
        overrides = ConfigOverrides(lang_backend=new_lang)
        merged = overrides.merge_into(base_config)
        assert merged.lang_backend.api.base_url == "http://lang-api.example.com/v1"
        assert merged.tts_backend.backend == base_config.tts_backend.backend

    def test_merge_both_overrides(self, base_config: Config) -> None:
        new_tts = TtsBackendConfig(
            backend="api",
            api=ApiBackendConfig(base_url="http://tts-api.example.com"),
        )
        new_lang = LangBackendConfig(
            api=ApiBackendConfig(base_url="http://new-lang.example.com/v1"),
        )
        overrides = ConfigOverrides(tts_backend=new_tts, lang_backend=new_lang)
        merged = overrides.merge_into(base_config)
        assert merged.tts_backend.backend == "api"
        assert merged.lang_backend.api.base_url == "http://new-lang.example.com/v1"

    def test_merge_does_not_mutate_base(self, base_config: Config) -> None:
        overrides = ConfigOverrides(
            tts_backend=TtsBackendConfig(
                backend="api",
                api=ApiBackendConfig(base_url="http://tts-api.example.com"),
            )
        )
        overrides.merge_into(base_config)
        assert base_config.tts_backend.backend == "local"

    def test_serialization_excludes_none(self) -> None:
        overrides = ConfigOverrides(
            tts_backend=TtsBackendConfig(
                backend="api",
                api=ApiBackendConfig(base_url="http://tts-api.example.com"),
            )
        )
        dumped = overrides.model_dump(exclude_none=True)
        assert "lang_backend" not in dumped
        assert dumped["tts_backend"]["backend"] == "api"


class TestResolveLangApiConfig:
    def test_defaults_returns_lang_backend(self) -> None:
        config = Config(stt_model_ttl=0, tts_model_ttl=0, vad_model_ttl=0, enable_ui=False)
        result = resolve_lang_api_config(config)
        assert result.base_url == config.lang_backend.api.base_url

    def test_chat_completion_only_uses_legacy(self, caplog: pytest.LogCaptureFixture) -> None:
        config = Config(
            stt_model_ttl=0,
            tts_model_ttl=0,
            vad_model_ttl=0,
            enable_ui=False,
            chat_completion_base_url="http://custom-llm.example.com/v1",
            chat_completion_api_key=SecretStr("custom-key"),
        )
        with caplog.at_level(logging.WARNING):
            result = resolve_lang_api_config(config)
        assert result.base_url == "http://custom-llm.example.com/v1"
        assert result.api_key.get_secret_value() == "custom-key"
        assert "deprecated" in caplog.text.lower()

    def test_lang_backend_explicit_takes_precedence(self) -> None:
        lang = LangBackendConfig(
            api=ApiBackendConfig(
                base_url="http://explicit-lang.example.com/v1",
                api_key=SecretStr("lang-key"),
            ),
        )
        config = Config(
            stt_model_ttl=0,
            tts_model_ttl=0,
            vad_model_ttl=0,
            enable_ui=False,
            lang_backend=lang,
        )
        result = resolve_lang_api_config(config)
        assert result.base_url == "http://explicit-lang.example.com/v1"
        assert result.api_key.get_secret_value() == "lang-key"

    def test_both_set_lang_backend_wins_with_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        lang = LangBackendConfig(
            api=ApiBackendConfig(
                base_url="http://explicit-lang.example.com/v1",
                api_key=SecretStr("lang-key"),
            ),
        )
        config = Config(
            stt_model_ttl=0,
            tts_model_ttl=0,
            vad_model_ttl=0,
            enable_ui=False,
            lang_backend=lang,
            chat_completion_base_url="http://legacy.example.com/v1",
            chat_completion_api_key=SecretStr("legacy-key"),
        )
        with caplog.at_level(logging.WARNING):
            result = resolve_lang_api_config(config)
        assert result.base_url == "http://explicit-lang.example.com/v1"
        assert "deprecated" in caplog.text.lower() or "LANG_BACKEND" in caplog.text
