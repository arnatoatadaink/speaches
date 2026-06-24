from __future__ import annotations

import logging
import platform
import shutil
import subprocess
import tempfile
import time
from typing import TYPE_CHECKING, Any, Literal

import huggingface_hub
from pydantic import BaseModel
import soundfile as sf

from speaches.api_types import Model
from speaches.audio import Audio
from speaches.executors.shared.base_model_manager import BaseModelManager
from speaches.hf_utils import (
    HfModelFilter,
    extract_language_list,
    get_cached_model_repos_info,
    get_model_card_data_from_cached_repo_info,
    list_model_files,
)
from speaches.model_registry import ModelRegistry
from speaches.tracing import traced_generator

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    import numpy as np

    from speaches.config import KokoroCppConfig
    from speaches.executors.shared.handler_protocol import SpeechRequest, SpeechResponse

TTS_CPP_BINARY = "tts-cli"
TASK_NAME_TAG = "text-to-speech"
SAMPLE_RATE = 24000

logger = logging.getLogger(__name__)

hf_model_filter = HfModelFilter(
    task=TASK_NAME_TAG,
    library_name="gguf",
    model_name="Kokoro",
)


def is_kokoro_cpp_available() -> bool:
    return shutil.which(TTS_CPP_BINARY) is not None


class KokoroCppModelFileSet(BaseModel):
    model: Path
    # Pending TTS.cpp verification (MBC-21): may need --voices-dir flag if voices are external to GGUF
    voices_dir: Path | None = None


class KokoroCppModelRegistry(ModelRegistry[Model, KokoroCppModelFileSet]):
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

    def get_model_files(self, model_id: str) -> KokoroCppModelFileSet:
        model_files = list(list_model_files(model_id))
        model_file_path = _find_model_file(model_files)
        voices_dir = _find_voices_dir(model_files)
        return KokoroCppModelFileSet(model=model_file_path, voices_dir=voices_dir)

    def download_model_files(self, model_id: str, *, tqdm_class: type[Any] | None = None) -> None:
        kwargs: dict[str, Any] = {}
        if tqdm_class is not None:
            kwargs["tqdm_class"] = tqdm_class
        huggingface_hub.snapshot_download(repo_id=model_id, repo_type="model", **kwargs)


def _find_model_file(model_files: list[Path]) -> Path:
    for ext in (".gguf", ".bin", ".onnx"):
        for file_path in model_files:
            if file_path.suffix == ext and file_path.stem != "README":
                return file_path
    msg = f"No kokoro.cpp model file found in {model_files}"
    raise FileNotFoundError(msg)


def _find_voices_dir(model_files: list[Path]) -> Path | None:
    for file_path in model_files:
        if file_path.parent.name == "voices" and file_path.suffix == ".bin":
            return file_path.parent
    return None


kokoro_cpp_model_registry = KokoroCppModelRegistry(hf_model_filter=hf_model_filter)


class KokoroCppModelPath:
    def __init__(self, model_files: KokoroCppModelFileSet) -> None:
        self.model_files = model_files


class KokoroCppModelManager(BaseModelManager[KokoroCppModelPath]):
    def __init__(self, ttl: int, kokoro_cpp_config: KokoroCppConfig) -> None:
        super().__init__(ttl)
        self.kokoro_cpp_config = kokoro_cpp_config

    def _load_fn(self, model_id: str) -> KokoroCppModelPath:
        model_files = kokoro_cpp_model_registry.get_model_files(model_id)
        return KokoroCppModelPath(model_files)

    @traced_generator()
    def handle_speech_request(
        self,
        request: SpeechRequest,
        **_kwargs,
    ) -> SpeechResponse:
        if request.speed != 1.0:
            logger.warning(
                f"kokoro.cpp does not support speed parameter (got {request.speed}), using default speed 1.0"
            )

        start = time.perf_counter()
        gpu_backend = _resolve_gpu_backend(self.kokoro_cpp_config.gpu_backend)
        with self.load_model(request.model) as model_path:
            audio_data, actual_sr = _synthesize_via_subprocess(
                model_path=str(model_path.model_files.model),
                text=request.text,
                voice=request.voice,
                n_threads=self.kokoro_cpp_config.n_threads,
                gpu_backend=gpu_backend,
            )
            yield Audio(audio_data, sample_rate=actual_sr)

        logger.info(
            f"Generated audio for {len(request.text)} characters in {time.perf_counter() - start:.2f}s (kokoro.cpp)"
        )


def _resolve_gpu_backend(gpu_backend: Literal["auto", "metal", "cpu"]) -> Literal["metal", "cpu"]:
    if gpu_backend == "auto":
        return "metal" if platform.system() == "Darwin" else "cpu"
    if gpu_backend == "metal" and platform.system() != "Darwin":
        logger.warning("gpu_backend=metal is only supported on macOS, falling back to cpu")
        return "cpu"
    return gpu_backend


def _synthesize_via_subprocess(
    *,
    model_path: str,
    text: str,
    voice: str,
    n_threads: int,
    gpu_backend: Literal["metal", "cpu"],
) -> tuple[np.typing.NDArray[np.float32], int]:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp_file:
        cmd = [
            TTS_CPP_BINARY,
            "--model-path",
            model_path,
            "--prompt",
            text,
            "--voice",
            voice,
            "--save-path",
            tmp_file.name,
            "--n-threads",
            str(n_threads),
        ]
        if gpu_backend == "metal":
            cmd.append("--use-metal")

        result = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=120)
        if result.returncode != 0:
            msg = f"tts-cli failed (exit {result.returncode}): {result.stderr}"
            raise RuntimeError(msg)

        audio_data, actual_sr = sf.read(tmp_file.name, dtype="float32")
        if actual_sr != SAMPLE_RATE:
            logger.warning(f"kokoro.cpp output sample rate ({actual_sr}) differs from expected ({SAMPLE_RATE})")
        return audio_data, actual_sr
