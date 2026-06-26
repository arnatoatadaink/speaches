from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Literal

from speaches.executors.kokoro import KokoroModelManager, KokoroModelRegistry, kokoro_model_registry
from speaches.executors.kokoro_cpp import (
    KokoroCppModelManager,
    KokoroCppModelRegistry,
    is_kokoro_cpp_available,
    kokoro_cpp_model_registry,
)
from speaches.executors.parakeet import (
    NemoConformerTdtModelRegistry,
    ParakeetModelManager,
    parakeet_model_registry,
)
from speaches.executors.piper import PiperModelManager, PiperModelRegistry, piper_model_registry
from speaches.executors.pyannote_diarization import (
    PyannoteDiarizationModelManager,
    PyannoteDiarizationModelRegistry,
    pyannote_diarization_model_registry,
)
from speaches.executors.qwen_asr import (
    QwenAsrModelManager,
    QwenAsrModelRegistry,
    is_qwen_asr_available,
    qwen_asr_model_registry,
)
from speaches.executors.shared.executor import Executor
from speaches.executors.silero_vad_v5 import SileroVADModelManager, SileroVADModelRegistry, silero_vad_model_registry
from speaches.executors.voicevox import VoiceVoxModelManager, VoiceVoxModelRegistry, voicevox_model_registry
from speaches.executors.wespeaker_speaker_embedding import (
    WespeakerSpeakerEmbeddingModelManager,
    WespeakerSpeakerEmbeddingModelRegistry,
    wespeaker_speaker_embedding_model_registry,
)
from speaches.executors.whisper import WhisperModelManager, WhisperModelRegistry, whisper_model_registry
from speaches.executors.whisper_cpp import (
    WhisperCppModelManager,
    WhisperCppModelRegistry,
    is_whisper_cpp_available,
    whisper_cpp_model_registry,
)

if TYPE_CHECKING:
    from speaches.config import Config

logger = logging.getLogger(__name__)

TRANSLATION_CAPABLE_ENGINES: frozenset[str] = frozenset({"whisper", "whisper_cpp"})


class ExecutorRegistry:
    def __init__(self, config: Config) -> None:
        self._stt_executors: list[Executor[Any, Any]] = self._build_stt_executors(config)
        self._tts_executors: list[Executor[Any, Any]] = self._build_tts_executors(config)
        self._vad_executor: Executor[SileroVADModelManager, SileroVADModelRegistry] = self._build_vad_executor(config)
        self._wespeaker_speaker_embedding_executor: Executor[
            WespeakerSpeakerEmbeddingModelManager, WespeakerSpeakerEmbeddingModelRegistry
        ] = self._build_wespeaker_speaker_embedding_executor()
        self._pyannote_diarization_executor: Executor[
            PyannoteDiarizationModelManager, PyannoteDiarizationModelRegistry
        ] = self._build_pyannote_diarization_executor()

    @staticmethod
    def _build_stt_executors(config: Config) -> list[Executor[Any, Any]]:
        executors: list[Executor[Any, Any]] = [
            Executor[WhisperModelManager, WhisperModelRegistry](
                name="whisper",
                model_manager=WhisperModelManager(config.stt_model_ttl, config.whisper),
                model_registry=whisper_model_registry,
                task="automatic-speech-recognition",
            ),
            Executor[ParakeetModelManager, NemoConformerTdtModelRegistry](
                name="parakeet",
                model_manager=ParakeetModelManager(config.stt_model_ttl, config.unstable_ort_opts),
                model_registry=parakeet_model_registry,
                task="automatic-speech-recognition",
            ),
        ]
        if is_whisper_cpp_available():
            logger.info("whisper.cpp (pywhispercpp) is available, registering whisper_cpp executor")
            executors.append(
                Executor[WhisperCppModelManager, WhisperCppModelRegistry](
                    name="whisper_cpp",
                    model_manager=WhisperCppModelManager(config.stt_model_ttl, config.whisper_cpp),
                    model_registry=whisper_cpp_model_registry,
                    task="automatic-speech-recognition",
                ),
            )
        else:
            logger.debug("whisper.cpp (pywhispercpp) is not available, skipping whisper_cpp executor")
        if is_qwen_asr_available():
            logger.info("qwen-asr is available, registering qwen_asr executor")
            executors.append(
                Executor[QwenAsrModelManager, QwenAsrModelRegistry](
                    name="qwen_asr",
                    model_manager=QwenAsrModelManager(config.stt_model_ttl, config.qwen_asr),
                    model_registry=qwen_asr_model_registry,
                    task="automatic-speech-recognition",
                ),
            )
        else:
            logger.debug("qwen-asr is not available, skipping qwen_asr executor")
        return executors

    @staticmethod
    def _build_tts_executors(config: Config) -> list[Executor[Any, Any]]:
        executors: list[Executor[Any, Any]] = [
            Executor[PiperModelManager, PiperModelRegistry](
                name="piper",
                model_manager=PiperModelManager(config.tts_model_ttl, config.unstable_ort_opts),
                model_registry=piper_model_registry,
                task="text-to-speech",
            ),
            Executor[KokoroModelManager, KokoroModelRegistry](
                name="kokoro",
                model_manager=KokoroModelManager(config.tts_model_ttl, config.unstable_ort_opts),
                model_registry=kokoro_model_registry,
                task="text-to-speech",
            ),
        ]
        if is_kokoro_cpp_available():
            logger.info("kokoro.cpp binary is available, registering kokoro_cpp executor")
            executors.append(
                Executor[KokoroCppModelManager, KokoroCppModelRegistry](
                    name="kokoro_cpp",
                    model_manager=KokoroCppModelManager(config.tts_model_ttl, config.kokoro_cpp),
                    model_registry=kokoro_cpp_model_registry,
                    task="text-to-speech",
                ),
            )
        else:
            logger.debug("kokoro.cpp binary is not available, skipping kokoro_cpp executor")
        executors.append(
            Executor[VoiceVoxModelManager, VoiceVoxModelRegistry](
                name="voicevox",
                model_manager=VoiceVoxModelManager(
                    config.tts_model_ttl,
                    url=config.voicevox.url,
                    default_speaker_id=config.voicevox.speaker_id,
                ),
                model_registry=voicevox_model_registry,
                task="text-to-speech",
            ),
        )
        return executors

    @staticmethod
    def _build_vad_executor(config: Config) -> Executor[SileroVADModelManager, SileroVADModelRegistry]:
        return Executor[SileroVADModelManager, SileroVADModelRegistry](
            name="vad",
            model_manager=SileroVADModelManager(config.vad_model_ttl, config.unstable_ort_opts),
            model_registry=silero_vad_model_registry,
            task="voice-activity-detection",
        )

    @staticmethod
    def _build_wespeaker_speaker_embedding_executor() -> Executor[
        WespeakerSpeakerEmbeddingModelManager, WespeakerSpeakerEmbeddingModelRegistry
    ]:
        return Executor[WespeakerSpeakerEmbeddingModelManager, WespeakerSpeakerEmbeddingModelRegistry](
            name="wespeaker-speaker-embedding",
            model_manager=WespeakerSpeakerEmbeddingModelManager(0),  # HACK: hardcoded ttl
            model_registry=wespeaker_speaker_embedding_model_registry,
            task="speaker-embedding",
        )

    @staticmethod
    def _build_pyannote_diarization_executor() -> Executor[
        PyannoteDiarizationModelManager, PyannoteDiarizationModelRegistry
    ]:
        return Executor[PyannoteDiarizationModelManager, PyannoteDiarizationModelRegistry](
            name="pyannote-diarization",
            model_manager=PyannoteDiarizationModelManager(-1),  # HACK: hardcoded ttl
            model_registry=pyannote_diarization_model_registry,
            task="speaker-diarization",
        )

    def rebuild_stt(self, config: Config) -> None:
        old = self._stt_executors
        self._stt_executors = self._build_stt_executors(config)
        self._graceful_shutdown(old)

    def rebuild_tts(self, config: Config) -> None:
        old = self._tts_executors
        self._tts_executors = self._build_tts_executors(config)
        self._graceful_shutdown(old)

    @staticmethod
    def _graceful_shutdown(old_executors: list[Executor[Any, Any]]) -> None:
        for executor in old_executors:
            for sdm in list(executor.model_manager.loaded_models.values()):
                if sdm.model is None:
                    continue
                with sdm.rlock:
                    if sdm.ref_count == 0 and sdm.model is not None:
                        try:
                            sdm.unload()
                        except ValueError:
                            logger.debug(f"Skipped unloading {sdm.model_id} during graceful shutdown")

    @property
    def transcription(self) -> tuple[Executor[Any, Any], ...]:
        return tuple(self._stt_executors)

    @property
    def translation(self) -> tuple[Executor[Any, Any], ...]:
        return tuple(e for e in self._stt_executors if e.name in TRANSLATION_CAPABLE_ENGINES)

    @property
    def text_to_speech(self) -> tuple[Executor[Any, Any], ...]:
        return tuple(self._tts_executors)

    @property
    def speaker_embedding(self) -> tuple[Executor[Any, Any], ...]:
        return (self._wespeaker_speaker_embedding_executor,)

    @property
    def diarization(self) -> tuple[Executor[Any, Any], ...]:
        return (self._pyannote_diarization_executor,)

    @property
    def vad(self) -> Executor[SileroVADModelManager, SileroVADModelRegistry]:
        return self._vad_executor

    def all_executors(self) -> tuple[Executor[Any, Any], ...]:
        return (
            *self._stt_executors,
            *self._tts_executors,
            self._vad_executor,
            self._wespeaker_speaker_embedding_executor,
            self._pyannote_diarization_executor,
        )

    def download_model_by_id(self, model_id: str, *, tqdm_class: type[Any] | None = None) -> bool:
        for executor in self.all_executors():
            if model_id in [model.id for model in executor.model_registry.list_remote_models()]:
                return executor.model_registry.download_model_files_if_not_exist(model_id, tqdm_class=tqdm_class)
        raise ValueError(f"Model '{model_id}' not found")

    def preload_model_by_id(self, model_id: str, *, kind: Literal["stt", "tts"]) -> bool:
        executors = self._stt_executors if kind == "stt" else self._tts_executors
        for executor in executors:
            if model_id in [model.id for model in executor.model_registry.list_local_models()]:
                executor.model_manager.preload_model(model_id)
                return True
        logger.warning(
            f"Model '{model_id}' not found locally for {kind} preload. "
            "Ensure the model is downloaded first (e.g., via prefetch_models)."
        )
        return False

    def unload_model_by_id(self, model_id: str) -> bool:
        for executor in self.all_executors():
            if model_id in executor.model_manager.loaded_models:
                executor.model_manager.unload_model(model_id)
                return True
        return False

    def list_loaded_models(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        categorized: list[tuple[str, list[Executor[Any, Any]]]] = [
            ("stt", self._stt_executors),
            ("tts", self._tts_executors),
            ("vad", [self._vad_executor]),
            ("embedding", [self._wespeaker_speaker_embedding_executor]),
            ("diarization", [self._pyannote_diarization_executor]),
        ]
        for kind, executors in categorized:
            for executor in executors:
                for model_id, sdm in list(executor.model_manager.loaded_models.items()):
                    expires_in = sdm.expires_in
                    if sdm.ref_count > 0:
                        status = "in_use"
                    elif expires_in is not None:
                        status = "expiring"
                    else:
                        status = "preloaded"
                    result.append(
                        {
                            "model_id": model_id,
                            "kind": kind,
                            "ref_count": sdm.ref_count,
                            "status": status,
                            "configured_ttl": sdm.ttl,
                            "expires_in": expires_in,
                        }
                    )
        return result
