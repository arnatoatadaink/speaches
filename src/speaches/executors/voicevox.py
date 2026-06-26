from collections.abc import Generator
import io
import logging
import time

import httpx
import numpy as np
import soundfile as sf

from speaches.api_types import Model
from speaches.audio import Audio
from speaches.executors.shared.base_model_manager import BaseModelManager
from speaches.executors.shared.handler_protocol import SpeechRequest, SpeechResponse
from speaches.hf_utils import HfModelFilter
from speaches.model_registry import ModelRegistry

VOICEVOX_MODEL_ID = "voicevox/voicevox"
SAMPLE_RATE = 24000

logger = logging.getLogger(__name__)

hf_model_filter = HfModelFilter(
    library_name="voicevox",
    task="text-to-speech",
    tags={"speaches", "voicevox"},
)


class VoiceVoxModel(Model):
    sample_rate: int


class VoiceVoxModelRegistry(ModelRegistry):
    def list_remote_models(self) -> Generator[VoiceVoxModel]:
        return
        yield

    def list_local_models(self) -> Generator[VoiceVoxModel]:
        yield VoiceVoxModel(
            id=VOICEVOX_MODEL_ID,
            created=0,
            owned_by="voicevox",
            task="text-to-speech",
            sample_rate=SAMPLE_RATE,
        )

    def get_model_files(self, _model_id: str) -> None:
        return None

    def download_model_files(self, _model_id: str, *, tqdm_class: type | None = None) -> None:
        pass


voicevox_model_registry = VoiceVoxModelRegistry(hf_model_filter=hf_model_filter)


class VoiceVoxModelManager(BaseModelManager[httpx.Client]):
    def __init__(self, ttl: int, url: str, default_speaker_id: int) -> None:
        super().__init__(ttl)
        self._url = url
        self._default_speaker_id = default_speaker_id

    def _load_fn(self, _model_id: str) -> httpx.Client:
        return httpx.Client(
            base_url=self._url,
            timeout=httpx.Timeout(timeout=60.0, connect=10.0),
        )

    def handle_speech_request(
        self,
        request: SpeechRequest,
        **_kwargs,
    ) -> SpeechResponse:
        try:
            speaker_id = int(request.voice)
        except (ValueError, TypeError):
            speaker_id = self._default_speaker_id

        with self.load_model(request.model) as client:
            start = time.perf_counter()

            try:
                audio_query_resp = client.post(
                    "/audio_query",
                    params={"text": request.text, "speaker": speaker_id},
                )
                audio_query_resp.raise_for_status()
            except httpx.ConnectError as e:
                raise RuntimeError(
                    f"Failed to connect to VoiceVox engine at {self._url}. "
                    "Ensure VoiceVox is running (Docker: docker run -p 50021:50021 voicevox/voicevox:cpu)."
                ) from e

            audio_query = audio_query_resp.json()
            if request.speed != 1.0:
                audio_query["speedScale"] = request.speed

            try:
                synthesis_resp = client.post(
                    "/synthesis",
                    params={"speaker": speaker_id},
                    json=audio_query,
                )
                synthesis_resp.raise_for_status()
            except httpx.ConnectError as e:
                raise RuntimeError(f"Failed to connect to VoiceVox engine at {self._url}.") from e

            wav_bytes = synthesis_resp.content
            audio_data, actual_sample_rate = sf.read(io.BytesIO(wav_bytes), dtype="float32")
            if audio_data.ndim > 1:
                audio_data = audio_data[:, 0]

            logger.info(
                f"VoiceVox synthesized {len(request.text)} characters in {time.perf_counter() - start:.2f}s "
                f"(speaker_id={speaker_id})"
            )
            yield Audio(audio_data.astype(np.float32), sample_rate=actual_sample_rate)
