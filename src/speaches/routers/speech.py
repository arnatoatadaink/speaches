from collections.abc import Generator
import logging
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
import httpx
from pydantic import BaseModel, Field

from speaches.api_tts_forwarder import ApiTtsForwarder, iter_response_bytes
from speaches.api_types import (
    DEFAULT_SPEECH_RESPONSE_FORMAT,
    MAX_SPEECH_SAMPLE_RATE,
    MIN_SPEECH_SAMPLE_RATE,
    SpeechAudioDeltaEvent,
    SpeechAudioDoneEvent,
    SpeechAudioTokenUsage,
    SpeechResponseFormat,
)
from speaches.audio import Audio, stream_audio_as_formatted_bytes
from speaches.dependencies import ConfigDependency, ConfigManagerDependency, ExecutorRegistryDependency
from speaches.executors.shared.handler_protocol import SpeechRequest
from speaches.hf_utils import get_model_repo_path
from speaches.model_aliases import ModelId
from speaches.routers.utils import find_executor_for_model_or_raise, get_model_card_data_or_raise
from speaches.text_utils import format_as_sse, strip_emojis, strip_markdown_emphasis

logger = logging.getLogger(__name__)

router = APIRouter(tags=["text-to-speech"])

RESPONSE_FORMAT_MIME_TYPE_MAP = {
    "pcm": "audio/pcm",
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "flac": "audio/flac",
    "opus": "audio/opus",
    "aac": "audio/aac",
}


def response_format_to_mime_type(response_format: SpeechResponseFormat) -> str:
    mime_type = RESPONSE_FORMAT_MIME_TYPE_MAP[response_format]
    # Adding additional information to help client in decoding
    # Per https://voysis.readme.io/docs/audio-guidelines
    # NOTE: I'm not sure how widely supported these additional parameters are so for now they are commented out
    # if response_format == "pcm":
    #     mime_type += f";rate={audio.sample_rate}"
    #     mime_type += ";bits=16"
    #     mime_type += ";encoding=signed-int"
    #     mime_type += ";channels=1"
    #     mime_type += ";big-endian=false"
    return mime_type


class CreateSpeechRequestBody(BaseModel):
    model: ModelId
    input: str
    """The text to generate audio for."""
    voice: str
    response_format: SpeechResponseFormat = DEFAULT_SPEECH_RESPONSE_FORMAT
    # https://platform.openai.com/docs/api-reference/audio/createSpeech#audio-createspeech-voice
    speed: float = Field(default=1.0, ge=0.1, le=10.0)
    """The speed of the generated audio. 1.0 is the default. Different models have different supported speed ranges."""
    stream_format: Literal["audio", "sse"] = "audio"
    """The format to stream the audio in. Supported formats are sse and audio"""
    sample_rate: int | None = Field(None, ge=MIN_SPEECH_SAMPLE_RATE, le=MAX_SPEECH_SAMPLE_RATE)
    """Desired sample rate to convert the generated audio to. If not provided, the model's default sample rate will be used."""


def audio_gen_to_speech_audio_events(
    audio_generator: Generator[Audio],
) -> Generator[SpeechAudioDeltaEvent | SpeechAudioDoneEvent]:
    for audio in audio_generator:
        yield SpeechAudioDeltaEvent(audio=audio.to_base64())
    # HACK: token usage is not tracked in any way yet
    yield SpeechAudioDoneEvent(token_usage=SpeechAudioTokenUsage(input_tokens=0, output_tokens=0, total_tokens=0))


def speech_audio_events_to_sse(
    speech_audio_events: Generator[SpeechAudioDeltaEvent | SpeechAudioDoneEvent],
) -> Generator[str]:
    for event in speech_audio_events:
        yield format_as_sse(event.model_dump_json())


def _iter_with_release(
    response: httpx.Response,
    forwarder: ApiTtsForwarder,
) -> Generator[bytes]:
    try:
        yield from iter_response_bytes(response)
    finally:
        forwarder.release()


def _synthesize_via_api(body: CreateSpeechRequestBody, config_manager: ConfigManagerDependency) -> StreamingResponse:
    forwarder = config_manager.acquire_api_tts_forwarder()
    try:
        response = forwarder.synthesize(
            model=body.model,
            input_text=body.input,
            voice=body.voice,
            response_format=body.response_format,
            speed=body.speed,
            stream_format=body.stream_format,
            sample_rate=body.sample_rate,
        )
    except Exception:
        forwarder.release()
        raise
    media_type = (
        "text/event-stream" if body.stream_format == "sse" else response_format_to_mime_type(body.response_format)
    )
    return StreamingResponse(_iter_with_release(response, forwarder), media_type=media_type)


def _synthesize_locally(
    executor_registry: ExecutorRegistryDependency,
    body: CreateSpeechRequestBody,
) -> StreamingResponse:
    model_repo_path = get_model_repo_path(body.model)
    if model_repo_path is not None:
        model_card_data = get_model_card_data_or_raise(body.model)
        executor = find_executor_for_model_or_raise(body.model, model_card_data, executor_registry.text_to_speech)
    else:
        # Non-HF model: find by model ID directly in executor registries
        executor = None
        for exe in executor_registry.text_to_speech:
            if any(m.id == body.model for m in exe.model_registry.list_local_models()):
                executor = exe
                break
        if executor is None:
            raise HTTPException(
                status_code=404,
                detail=f"Model '{body.model}' is not installed locally. You can download the model using `POST /v1/models`",
            )

    speech_request = SpeechRequest(
        model=body.model,
        voice=body.voice,
        text=body.input,
        speed=body.speed,
    )
    try:
        audio_generator = executor.model_manager.handle_speech_request(
            speech_request,
        )
        if body.stream_format == "sse":
            if body.sample_rate is not None:
                logger.warning(
                    "sample_rate is ignored when stream_format=sse; audio is returned at the model's native sample rate"
                )
            return StreamingResponse(
                speech_audio_events_to_sse(audio_gen_to_speech_audio_events(audio_generator)),
                media_type="text/event-stream",
            )

        return StreamingResponse(
            stream_audio_as_formatted_bytes(
                audio_generator,
                audio_format=body.response_format,
                sample_rate=body.sample_rate,
            ),
            media_type=response_format_to_mime_type(body.response_format),
        )
    except ValueError as e:
        if "speed must be between" in str(e):
            logger.warning("Unsupported speed value requested for speech synthesis")
            raise HTTPException(status_code=422, detail=str(e)) from e
        raise


# https://platform.openai.com/docs/api-reference/audio/createSpeech
@router.post("/v1/audio/speech")
def synthesize(
    config: ConfigDependency,
    config_manager: ConfigManagerDependency,
    executor_registry: ExecutorRegistryDependency,
    body: CreateSpeechRequestBody,
) -> StreamingResponse:
    body.input = strip_emojis(body.input)
    body.input = strip_markdown_emphasis(body.input)

    if config.tts_backend.backend == "api":
        return _synthesize_via_api(body, config_manager)
    return _synthesize_locally(executor_registry, body)
