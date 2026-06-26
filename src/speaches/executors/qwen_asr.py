from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

import huggingface_hub
import openai.types.audio
from opentelemetry import trace
from pydantic import BaseModel

from speaches.api_types import Model
from speaches.executors.shared.base_model_manager import BaseModelManager
from speaches.executors.shared.handler_protocol import (  # noqa: TC001
    NonStreamingTranscriptionResponse,
    StreamingTranscriptionEvent,
    TranscriptionRequest,
)
from speaches.hf_utils import (
    HfModelFilter,
    extract_language_list,
    get_cached_model_repos_info,
    get_model_card_data_from_cached_repo_info,
    list_model_files,
)
from speaches.model_registry import ModelRegistry
from speaches.tracing import traced, traced_generator

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from qwen_asr import Qwen3ASRModel

    from speaches.config import QwenAsrConfig

TASK_NAME_TAG = "automatic-speech-recognition"

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

hf_model_filter = HfModelFilter(
    model_name="qwen3-asr",
    task=TASK_NAME_TAG,
)

# Map ISO 639 codes to Qwen3-ASR canonical language names
_ISO_TO_LANGUAGE: dict[str, str] = {
    "zh": "Chinese",
    "en": "English",
    "yue": "Cantonese",
    "ar": "Arabic",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "pt": "Portuguese",
    "id": "Indonesian",
    "it": "Italian",
    "ko": "Korean",
    "ru": "Russian",
    "th": "Thai",
    "vi": "Vietnamese",
    "ja": "Japanese",
    "tr": "Turkish",
    "hi": "Hindi",
    "ms": "Malay",
    "nl": "Dutch",
    "sv": "Swedish",
    "da": "Danish",
    "fi": "Finnish",
    "pl": "Polish",
    "cs": "Czech",
    "fil": "Filipino",
    "fa": "Persian",
    "el": "Greek",
    "ro": "Romanian",
    "hu": "Hungarian",
    "mk": "Macedonian",
}


def _resolve_language(language: str | None) -> str | None:
    if language is None:
        return None
    resolved = _ISO_TO_LANGUAGE.get(language.lower())
    if resolved is None:
        logger.warning(f"Unknown language code '{language}', passing as-is to Qwen3-ASR")
        return language
    return resolved


def is_qwen_asr_available() -> bool:
    try:
        import qwen_asr  # noqa: F401

        return True
    except ImportError:
        return False


class QwenAsrModelFiles(BaseModel):
    config: Path


class QwenAsrModelRegistry(ModelRegistry[Model, QwenAsrModelFiles]):
    def list_remote_models(self) -> Generator[Model]:
        models = huggingface_hub.list_models(**self.hf_model_filter.list_model_kwargs(), cardData=True)
        for model in models:
            assert model.created_at is not None and model.card_data is not None, model
            yield Model(
                id=model.id,
                created=int(model.created_at.timestamp()),
                owned_by=model.id.split("/")[0],
                language=extract_language_list(model.card_data),
                task=TASK_NAME_TAG,
            )

    def list_local_models(self) -> Generator[Model]:
        cached_model_repos_info = get_cached_model_repos_info()
        for cached_repo_info in cached_model_repos_info:
            model_card_data = get_model_card_data_from_cached_repo_info(cached_repo_info)
            if model_card_data is None:
                continue
            if self.hf_model_filter.passes_filter(cached_repo_info.repo_id, model_card_data):
                yield Model(
                    id=cached_repo_info.repo_id,
                    created=int(cached_repo_info.last_modified),
                    owned_by=cached_repo_info.repo_id.split("/")[0],
                    language=extract_language_list(model_card_data),
                    task=TASK_NAME_TAG,
                )

    def get_model_files(self, model_id: str) -> QwenAsrModelFiles:
        model_files = list(list_model_files(model_id))
        config_file_path = next(
            (f for f in model_files if f.name == "config.json"),
            None,
        )
        if config_file_path is None:
            raise FileNotFoundError(f"config.json not found for model: {model_id}")
        return QwenAsrModelFiles(config=config_file_path)

    def download_model_files(self, model_id: str, *, tqdm_class: type[Any] | None = None) -> None:
        kwargs: dict[str, Any] = {}
        if tqdm_class is not None:
            kwargs["tqdm_class"] = tqdm_class
        huggingface_hub.snapshot_download(
            repo_id=model_id,
            repo_type="model",
            allow_patterns=["*.json", "*.safetensors", "README.md"],
            **kwargs,
        )


qwen_asr_model_registry = QwenAsrModelRegistry(hf_model_filter=hf_model_filter)


class QwenAsrModelManager(BaseModelManager["Qwen3ASRModel"]):
    def __init__(self, ttl: int, qwen_asr_config: QwenAsrConfig) -> None:
        super().__init__(ttl)
        self.qwen_asr_config = qwen_asr_config

    def _load_fn(self, model_id: str) -> Qwen3ASRModel:
        from qwen_asr import Qwen3ASRModel

        return Qwen3ASRModel.from_pretrained(
            model_id,
            device_map=self.qwen_asr_config.inference_device,
        )

    @traced()
    def handle_non_streaming_transcription_request(
        self,
        request: TranscriptionRequest,
        **_kwargs,
    ) -> NonStreamingTranscriptionResponse:
        if request.response_format not in ("text", "json"):
            raise NotImplementedError(
                f"'{request.response_format}' response format is not supported for '{request.model}' model."
            )
        timelog_start = time.perf_counter()
        language = _resolve_language(request.language)
        with self.load_model(request.model) as qwen_model:
            results = qwen_model.transcribe(
                audio=(request.audio.data, request.audio.sample_rate),
                language=language,
            )
            text = results[0].text if results else ""
            logger.info(
                f"Transcribed {request.audio.duration:.2f}s of audio in {time.perf_counter() - timelog_start:.2f}s"
            )
            match request.response_format:
                case "text":
                    return text, "text/plain"
                case "json":
                    return openai.types.audio.Transcription(text=text)

    @traced_generator()
    def handle_streaming_transcription_request(
        self,
        request: TranscriptionRequest,
        **_kwargs,
    ) -> Generator[StreamingTranscriptionEvent]:
        raise NotImplementedError(f"'{request.model}' does not support streaming transcription.")

    def handle_transcription_request(
        self, request: TranscriptionRequest, **kwargs
    ) -> NonStreamingTranscriptionResponse | Generator[StreamingTranscriptionEvent]:
        if request.stream:
            return self.handle_streaming_transcription_request(request, **kwargs)
        else:
            return self.handle_non_streaming_transcription_request(request, **kwargs)
