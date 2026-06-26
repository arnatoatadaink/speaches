import logging
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

type Device = Literal["cpu", "cuda", "auto"]

# https://github.com/OpenNMT/CTranslate2/blob/master/docs/quantization.md#quantize-on-model-conversion
type Quantization = Literal[
    "int8", "int8_float16", "int8_bfloat16", "int8_float32", "int16", "float16", "bfloat16", "float32", "default"
]


class ApiBackendConfig(BaseModel):
    provider: str = "openai"
    base_url: str = ""
    api_key: SecretStr = SecretStr("")
    model_id: str = ""


class SttBackendConfig(BaseModel):
    backend: Literal["local"] = "local"

    @model_validator(mode="before")
    @classmethod
    def validate_backend_local_only(cls, data: Any) -> Any:
        if isinstance(data, dict):
            backend = data.get("backend", "local")
            if backend != "local":
                raise ValueError(
                    f"STT backend must be 'local', got '{backend}'. "
                    "STT API forwarding is not supported because it would break the existing SSE streaming protocol "
                    "(stream=True). Use local inference engines (Whisper, Parakeet) instead."
                )
        return data


class TtsBackendConfig(BaseModel):
    backend: Literal["local", "api"] = "local"
    api: ApiBackendConfig = ApiBackendConfig()

    @model_validator(mode="after")
    def validate_api_base_url(self) -> Self:
        if self.backend == "api" and not self.api.base_url:
            raise ValueError("TTS backend is set to 'api' but api.base_url is empty. Provide a valid base URL.")
        return self


class LangBackendConfig(BaseModel):
    backend: Literal["api"] = "api"
    api: ApiBackendConfig = ApiBackendConfig(
        base_url="http://localhost:11434/v1",
        api_key=SecretStr("cant-be-empty"),
    )

    @model_validator(mode="after")
    def validate_api_base_url(self) -> Self:
        if not self.api.base_url:
            raise ValueError("Lang backend api.base_url is empty. Provide a valid base URL.")
        return self


class WhisperConfig(BaseModel):
    """See https://github.com/SYSTRAN/faster-whisper/blob/master/faster_whisper/transcribe.py#L599."""

    inference_device: Device = "auto"
    device_index: int | list[int] = 0
    compute_type: Quantization = "default"  # TODO: should this even be a configuration option?
    cpu_threads: int = 0
    num_workers: int = 1


type CppGpuBackend = Literal["auto", "cuda", "vulkan", "rocm", "cpu"]


class WhisperCppConfig(BaseModel):
    gpu_backend: CppGpuBackend = "auto"
    device_id: int = 0
    n_threads: int = 4


class KokoroCppConfig(BaseModel):
    # TTS.cpp currently only supports Metal (macOS) GPU acceleration
    gpu_backend: Literal["auto", "metal", "cpu"] = "auto"
    n_threads: int = 4


class QwenAsrConfig(BaseModel):
    inference_device: Device = "cpu"


class VoiceVoxConfig(BaseModel):
    url: str = "http://localhost:50021"
    speaker_id: int = 1


class OrtOptions(BaseModel):
    exclude_providers: list[str] = ["TensorrtExecutionProvider"]
    """
    List of ORT providers to exclude from the inference session.
    """
    provider_priority: dict[str, int] = {"CUDAExecutionProvider": 100}
    """
    Dictionary of ORT providers and their priority. The higher the value, the higher the priority. Default priority for a provider if not specified is 0.
    """
    provider_opts: dict[str, dict[str, Any]] = {}
    """
    Dictionary of ORT provider options. The keys are provider names, and the values are dictionaries of options.
    Example: {"CUDAExecutionProvider": {"cudnn_conv_algo_search": "DEFAULT"}}
    """


# TODO: document `alias` behaviour within the docstring
class Config(BaseSettings):
    """Configuration for the application. Values can be set via environment variables.

    Pydantic will automatically handle mapping uppercased environment variables to the corresponding fields.
    To populate nested, the environment should be prefixed with the nested field name and an underscore. For example,
    the environment variable `LOG_LEVEL` will be mapped to `log_level`, `WHISPER__INFERENCE_DEVICE`(note the double underscore) to `whisper.inference_device`, to set quantization to int8, use `WHISPER__COMPUTE_TYPE=int8`, etc.
    """

    model_config = SettingsConfigDict(env_nested_delimiter="__")

    stt_model_ttl: int = Field(default=300, ge=-1)
    """
    Time in seconds until a speech to text (stt) model is unloaded after last usage.
    -1: Never unload the model.
    0: Unload the model immediately after usage.
    """

    tts_model_ttl: int = Field(default=300, ge=-1)
    """
    Time in seconds until a text to speech (tts) model is unloaded after last usage.
    -1: Never unload the model.
    0: Unload the model immediately after usage.
    """

    vad_model_ttl: int = Field(default=-1, ge=-1)
    """
    Time in seconds until a voice activation detection (VAD) model is unloaded after last usage.
    -1: Never unload the model.
    0: Unload the model immediately after usage.
    """

    api_key: SecretStr | None = None
    """
    If set, the API key will be required for all API requests.
    The following endpoints remain publicly accessible without authentication:
    - /health (health check endpoint)
    - /docs (API documentation)
    - /openapi.json (OpenAPI schema)
    - Web UI (Gradio interface)
    """
    log_level: str = "info"
    """
    Logging level. One of: 'debug', 'info', 'warning', 'error', 'critical'.
    """
    host: str = Field(alias="UVICORN_HOST", default="0.0.0.0")
    port: int = Field(alias="UVICORN_PORT", default=8000)
    allow_origins: list[str] | None = None
    """
    https://docs.pydantic.dev/latest/concepts/pydantic_settings/#parsing-environment-variable-values
    Usage:
        `export ALLOW_ORIGINS='["http://localhost:3000", "http://localhost:3001"]'`
        `export ALLOW_ORIGINS='["*"]'`
    """

    enable_ui: bool = True
    """
    Whether to enable the Gradio UI. You may want to disable this if you want to minimize the dependencies and slightly improve the startup time.
    """

    whisper: WhisperConfig = WhisperConfig()
    whisper_cpp: WhisperCppConfig = WhisperCppConfig()
    kokoro_cpp: KokoroCppConfig = KokoroCppConfig()
    qwen_asr: QwenAsrConfig = QwenAsrConfig()
    voicevox: VoiceVoxConfig = VoiceVoxConfig()

    # TODO: remove the underscore prefix from the field name
    _unstable_vad_filter: bool = True
    """
    Default value for VAD (Voice Activity Detection) filter in speech recognition endpoints.
    When enabled, the model will filter out non-speech segments. Useful for removing hallucinations in speech recognition caused by background silences.


    NOTE: having `_unstable_vad_filter: True` technically deviates from the OpenAI API specification, so you may want to set it to `False`.

    NOTE: This is an unstable feature and may change in the future.
    """

    loopback_host_url: str | None = None
    """
    If set this is the URL that the gradio app will use to connect to the API server hosting speaches.
    If not set the gradio app will use the url that the user connects to the gradio app on.
    """

    # TODO: document the below configuration options
    chat_completion_base_url: str = "http://localhost:11434/v1"
    chat_completion_api_key: SecretStr = SecretStr("cant-be-empty")

    unstable_ort_opts: OrtOptions = OrtOptions()

    stt_backend: SttBackendConfig = SttBackendConfig()
    tts_backend: TtsBackendConfig = TtsBackendConfig()
    lang_backend: LangBackendConfig = LangBackendConfig()

    otel_exporter_otlp_endpoint: str | None = None
    """
    OpenTelemetry OTLP exporter endpoint. If set, telemetry will be enabled.
    Example: 'http://localhost:4317'
    Shadows OTEL_EXPORTER_OTLP_ENDPOINT environment variable.
    """

    otel_service_name: str = "speaches"
    """
    OpenTelemetry service name for identifying this application in traces.
    Shadows OTEL_SERVICE_NAME environment variable.
    """

    prefetch_models: list[str] = []
    """
    List of model IDs to download from HuggingFace Hub during application startup.
    Network access is required. Models already present locally are skipped.
    Example: '["Systran/faster-whisper-large-v3", "hexgrad/Kokoro-82M"]'
    """

    stt_model_preload: str | None = None
    """
    STT model ID to load into memory during application startup.
    The model must already be present locally (e.g., via prefetch_models).
    No network access is performed. If the model is not found locally, a warning is logged and startup continues.
    Example: "Systran/faster-whisper-large-v3"
    """

    tts_model_preload: str | None = None
    """
    TTS model ID to load into memory during application startup.
    The model must already be present locally (e.g., via prefetch_models).
    No network access is performed. If the model is not found locally, a warning is logged and startup continues.
    Example: "hexgrad/Kokoro-82M"
    """


class ConfigOverrides(BaseModel):
    tts_backend: TtsBackendConfig | None = None
    lang_backend: LangBackendConfig | None = None

    def merge_into(self, base: Config) -> Config:
        updates: dict[str, Any] = {}
        if self.tts_backend is not None:
            updates["tts_backend"] = self.tts_backend
        if self.lang_backend is not None:
            updates["lang_backend"] = self.lang_backend
        return base.model_copy(update=updates)


def resolve_loopback_base_url(config: Config) -> str:
    if config.loopback_host_url is not None:
        return f"{config.loopback_host_url}/v1"
    host = "127.0.0.1" if config.host in ("0.0.0.0", "::") else config.host
    return f"http://{host}:{config.port}/v1"


def resolve_lang_api_config(config: Config) -> ApiBackendConfig:
    lang_api = config.lang_backend.api
    lang_explicitly_set = bool(config.lang_backend.model_fields_set - {"backend"})
    chat_completion_customized = (
        config.chat_completion_base_url != Config.model_fields["chat_completion_base_url"].default
    )

    if lang_explicitly_set:
        if chat_completion_customized:
            logger.warning(
                "Both chat_completion_base_url and LANG_BACKEND__API__BASE_URL are set. "
                "Using LANG_BACKEND__API__BASE_URL. "
                "chat_completion_base_url is deprecated, please remove it."
            )
        return lang_api

    if chat_completion_customized:
        logger.warning("chat_completion_base_url is deprecated. Use LANG_BACKEND__API__BASE_URL instead.")
        return ApiBackendConfig(
            base_url=config.chat_completion_base_url,
            api_key=config.chat_completion_api_key,
        )

    return lang_api
