from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

import huggingface_hub
import openai.types.audio
from pydantic import BaseModel

from speaches.api_types import Model
from speaches.executors.shared.base_model_manager import BaseModelManager
from speaches.hf_utils import (
    HfModelFilter,
    extract_language_list,
    get_cached_model_repos_info,
    get_model_card_data_from_cached_repo_info,
    list_model_files,
)
from speaches.model_registry import ModelRegistry
from speaches.text_utils import format_as_srt, format_as_vtt
from speaches.tracing import traced, traced_generator

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable
    from pathlib import Path

    from pywhispercpp.model import Model as WhisperCppModel
    from pywhispercpp.model import Segment as WhisperCppSegment

    from speaches.config import WhisperCppConfig
    from speaches.executors.shared.handler_protocol import (
        NonStreamingTranscriptionResponse,
        StreamingTranscriptionEvent,
        TranscriptionRequest,
        TranslationRequest,
        TranslationResponse,
    )
    from speaches.routers.stt import ResponseFormat


TASK_NAME_TAG = "automatic-speech-recognition"

logger = logging.getLogger(__name__)

hf_model_filter = HfModelFilter(
    task=TASK_NAME_TAG,
    model_name="whisper.cpp",
)


def is_whisper_cpp_available() -> bool:
    try:
        import pywhispercpp.model  # noqa: F401

        return True
    except ImportError:
        return False


class WhisperCppModelFileSet(BaseModel):
    model: Path


class WhisperCppModelRegistry(ModelRegistry[Model, WhisperCppModelFileSet]):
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

    def get_model_files(self, model_id: str) -> WhisperCppModelFileSet:
        model_files = list(list_model_files(model_id))
        model_file_path = _find_ggml_model_file(model_files)
        return WhisperCppModelFileSet(model=model_file_path)

    def download_model_files(self, model_id: str, *, tqdm_class: type[Any] | None = None) -> None:
        allow_patterns = ["*.bin", "*.gguf", "README.md"]
        kwargs: dict[str, Any] = {}
        if tqdm_class is not None:
            kwargs["tqdm_class"] = tqdm_class
        huggingface_hub.snapshot_download(repo_id=model_id, repo_type="model", allow_patterns=allow_patterns, **kwargs)


def _find_ggml_model_file(model_files: list[Path]) -> Path:
    for ext in (".bin", ".gguf"):
        for file_path in model_files:
            if file_path.suffix == ext and file_path.name != "README.md":
                return file_path
    msg = f"No GGML model file (.bin or .gguf) found in {model_files}"
    raise FileNotFoundError(msg)


whisper_cpp_model_registry = WhisperCppModelRegistry(hf_model_filter=hf_model_filter)


class WhisperCppModelManager(BaseModelManager["WhisperCppModel"]):
    def __init__(self, ttl: int, whisper_cpp_config: WhisperCppConfig) -> None:
        super().__init__(ttl)
        self.whisper_cpp_config = whisper_cpp_config

    def _load_fn(self, model_id: str) -> WhisperCppModel:
        from pywhispercpp.model import Model as WhisperCppModel

        model_files = whisper_cpp_model_registry.get_model_files(model_id)
        return WhisperCppModel(
            str(model_files.model),
            n_threads=self.whisper_cpp_config.n_threads,
            print_realtime=False,
            print_progress=False,
        )

    @traced()
    def handle_non_streaming_transcription_request(
        self,
        request: TranscriptionRequest,
        **_kwargs,
    ) -> NonStreamingTranscriptionResponse:
        if request.response_format == "diarized_json":
            raise NotImplementedError(
                f"'{request.response_format}' response format is not supported for '{request.model}' model."
            )
        timelog_start = time.perf_counter()
        with self.load_model(request.model) as whisper:
            segments = whisper.transcribe(
                request.audio.data,
                language=request.language,
                initial_prompt=request.prompt,
            )

            res = _segments_to_transcription_response(
                segments,
                audio_duration=request.audio.duration,
                language=request.language or "en",
                response_format=request.response_format,
            )
            logger.info(
                f"Transcribed {request.audio.duration:.1f}s of audio in {time.perf_counter() - timelog_start:.2f}s (whisper.cpp)"
            )
            return res

    @traced_generator()
    def handle_streaming_transcription_request(
        self,
        request: TranscriptionRequest,
        **_kwargs,
    ) -> Generator[StreamingTranscriptionEvent]:
        timelog_start = time.perf_counter()
        with self.load_model(request.model) as whisper:
            segments = list(
                whisper.transcribe(
                    request.audio.data,
                    language=request.language,
                    initial_prompt=request.prompt,
                )
            )

            for segment in segments:
                yield openai.types.audio.TranscriptionTextDeltaEvent(
                    type="transcript.text.delta", delta=segment.text, logprobs=None
                )

            yield openai.types.audio.TranscriptionTextDoneEvent(
                type="transcript.text.done",
                text="".join(segment.text for segment in segments),
                logprobs=None,
            )
        logger.info(
            f"Transcribed {request.audio.duration:.1f}s of audio in {time.perf_counter() - timelog_start:.2f}s (whisper.cpp streaming)"
        )

    def handle_transcription_request(
        self, request: TranscriptionRequest, **kwargs
    ) -> NonStreamingTranscriptionResponse | Generator[StreamingTranscriptionEvent]:
        if request.stream:
            return self.handle_streaming_transcription_request(request, **kwargs)
        else:
            return self.handle_non_streaming_transcription_request(request, **kwargs)

    @traced()
    def handle_translation_request(
        self,
        request: TranslationRequest,
        **_kwargs,
    ) -> TranslationResponse:
        if request.response_format == "diarized_json":
            raise NotImplementedError(
                f"'{request.response_format}' response format is not supported for '{request.model}' model."
            )
        with self.load_model(request.model) as whisper:
            segments = whisper.transcribe(
                request.audio.data,
                initial_prompt=request.prompt,
                translate=True,
            )

            return _segments_to_translation_response(
                segments,
                audio_duration=request.audio.duration,
                response_format=request.response_format,
            )


def _segments_text(segments: Iterable[WhisperCppSegment]) -> str:
    return "".join(segment.text for segment in segments).strip()


def _segment_start_seconds(segment: WhisperCppSegment) -> float:
    return segment.t0 / 100.0


def _segment_end_seconds(segment: WhisperCppSegment) -> float:
    return segment.t1 / 100.0


def _segments_to_transcription_response(
    segments: list[WhisperCppSegment],
    audio_duration: float,
    language: str,
    response_format: ResponseFormat,
) -> NonStreamingTranscriptionResponse:
    match response_format:
        case "text":
            return _segments_text(segments), "text/plain"
        case "json":
            return openai.types.audio.Transcription(text=_segments_text(segments))
        case "verbose_json":
            return openai.types.audio.TranscriptionVerbose(
                language=language,
                duration=audio_duration,
                text=_segments_text(segments),
                segments=[
                    openai.types.audio.TranscriptionSegment(
                        id=i,
                        seek=0,
                        start=_segment_start_seconds(segment),
                        end=_segment_end_seconds(segment),
                        text=segment.text,
                        tokens=[],
                        temperature=0,
                        avg_logprob=0,
                        compression_ratio=0,
                        no_speech_prob=0,
                    )
                    for i, segment in enumerate(segments)
                ],
            )
        case "vtt":
            return "".join(
                format_as_vtt(segment.text, _segment_start_seconds(segment), _segment_end_seconds(segment), i)
                for i, segment in enumerate(segments)
            ), "text/vtt"
        case "srt":
            return "".join(
                format_as_srt(segment.text, _segment_start_seconds(segment), _segment_end_seconds(segment), i)
                for i, segment in enumerate(segments)
            ), "text/plain"


def _segments_to_translation_response(
    segments: list[WhisperCppSegment],
    audio_duration: float,
    response_format: ResponseFormat,
) -> TranslationResponse:
    match response_format:
        case "text":
            return _segments_text(segments), "text/plain"
        case "json":
            return openai.types.audio.Translation(text=_segments_text(segments))
        case "verbose_json":
            return openai.types.audio.TranslationVerbose(
                language="en",
                duration=audio_duration,
                text=_segments_text(segments),
                segments=[
                    openai.types.audio.TranscriptionSegment(
                        id=i,
                        seek=0,
                        start=_segment_start_seconds(segment),
                        end=_segment_end_seconds(segment),
                        text=segment.text,
                        tokens=[],
                        temperature=0,
                        avg_logprob=0,
                        compression_ratio=0,
                        no_speech_prob=0,
                    )
                    for i, segment in enumerate(segments)
                ],
            )
        case "vtt":
            return "".join(
                format_as_vtt(segment.text, _segment_start_seconds(segment), _segment_end_seconds(segment), i)
                for i, segment in enumerate(segments)
            ), "text/vtt"
        case "srt":
            return "".join(
                format_as_srt(segment.text, _segment_start_seconds(segment), _segment_end_seconds(segment), i)
                for i, segment in enumerate(segments)
            ), "text/plain"
