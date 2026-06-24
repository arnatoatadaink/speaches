from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import numpy as np
import openai.types.audio
import pytest

if TYPE_CHECKING:
    from collections.abc import Generator

from speaches.audio import Audio
from speaches.executors.whisper_cpp import (
    WhisperCppModelManager,
    _find_ggml_model_file,
    _segment_end_seconds,
    _segment_start_seconds,
    _segments_to_transcription_response,
    _segments_to_translation_response,
    is_whisper_cpp_available,
)


def _make_segment(t0: int, t1: int, text: str) -> SimpleNamespace:
    return SimpleNamespace(t0=t0, t1=t1, text=text)


class TestFindGgmlModelFile:
    def test_bin_found(self) -> None:
        files = [Path("/models/model.bin")]
        assert _find_ggml_model_file(files) == Path("/models/model.bin")

    def test_gguf_found(self) -> None:
        files = [Path("/models/model.gguf")]
        assert _find_ggml_model_file(files) == Path("/models/model.gguf")

    def test_bin_preferred_over_gguf(self) -> None:
        files = [Path("/models/model.gguf"), Path("/models/model.bin")]
        assert _find_ggml_model_file(files) == Path("/models/model.bin")

    def test_readme_md_excluded(self) -> None:
        files = [Path("/models/README.md"), Path("/models/model.bin")]
        assert _find_ggml_model_file(files) == Path("/models/model.bin")

    def test_readme_md_only_raises(self) -> None:
        files = [Path("/models/README.md")]
        with pytest.raises(FileNotFoundError, match="No GGML model file"):
            _find_ggml_model_file(files)

    def test_empty_list_raises(self) -> None:
        with pytest.raises(FileNotFoundError, match="No GGML model file"):
            _find_ggml_model_file([])

    def test_unsupported_extension_only_raises(self) -> None:
        files = [Path("/models/model.txt"), Path("/models/model.safetensors")]
        with pytest.raises(FileNotFoundError, match="No GGML model file"):
            _find_ggml_model_file(files)


class TestSegmentTimestampConversion:
    def test_start_seconds_zero(self) -> None:
        seg = _make_segment(0, 100, "hello")
        assert _segment_start_seconds(seg) == 0.0

    def test_start_seconds_centiseconds_to_seconds(self) -> None:
        seg = _make_segment(150, 300, "hello")
        assert _segment_start_seconds(seg) == pytest.approx(1.5)

    def test_end_seconds_centiseconds_to_seconds(self) -> None:
        seg = _make_segment(0, 250, "hello")
        assert _segment_end_seconds(seg) == pytest.approx(2.5)

    def test_large_timestamp(self) -> None:
        seg = _make_segment(360000, 360100, "hello")
        assert _segment_start_seconds(seg) == pytest.approx(3600.0)
        assert _segment_end_seconds(seg) == pytest.approx(3601.0)


class TestSegmentsToTranscriptionResponse:
    @pytest.fixture
    def segments(self) -> list[SimpleNamespace]:
        return [
            _make_segment(0, 200, " Hello"),
            _make_segment(200, 500, " world."),
        ]

    def test_text_format(self, segments: list[SimpleNamespace]) -> None:
        result = _segments_to_transcription_response(
            segments, audio_duration=5.0, language="en", response_format="text"
        )
        text, mime = result
        assert text == "Hello world."
        assert mime == "text/plain"

    def test_json_format(self, segments: list[SimpleNamespace]) -> None:
        result = _segments_to_transcription_response(
            segments, audio_duration=5.0, language="en", response_format="json"
        )
        assert isinstance(result, openai.types.audio.Transcription)
        assert result.text == "Hello world."

    def test_verbose_json_format(self, segments: list[SimpleNamespace]) -> None:
        result = _segments_to_transcription_response(
            segments, audio_duration=5.0, language="en", response_format="verbose_json"
        )
        assert isinstance(result, openai.types.audio.TranscriptionVerbose)
        assert result.language == "en"
        assert result.duration == 5.0
        assert result.text == "Hello world."
        assert len(result.segments) == 2
        assert result.segments[0].start == pytest.approx(0.0)
        assert result.segments[0].end == pytest.approx(2.0)
        assert result.segments[1].start == pytest.approx(2.0)
        assert result.segments[1].end == pytest.approx(5.0)

    def test_vtt_format(self, segments: list[SimpleNamespace]) -> None:
        result = _segments_to_transcription_response(segments, audio_duration=5.0, language="en", response_format="vtt")
        text, mime = result
        assert mime == "text/vtt"
        assert text.startswith("WEBVTT")
        assert " Hello" in text
        assert " world." in text

    def test_srt_format(self, segments: list[SimpleNamespace]) -> None:
        result = _segments_to_transcription_response(segments, audio_duration=5.0, language="en", response_format="srt")
        text, mime = result
        assert mime == "text/plain"
        assert "1\n" in text
        assert "2\n" in text
        assert " Hello" in text


class TestSegmentsToTranslationResponse:
    @pytest.fixture
    def segments(self) -> list[SimpleNamespace]:
        return [
            _make_segment(0, 300, " Translated text."),
        ]

    def test_text_format(self, segments: list[SimpleNamespace]) -> None:
        result = _segments_to_translation_response(segments, audio_duration=3.0, response_format="text")
        text, mime = result
        assert text == "Translated text."
        assert mime == "text/plain"

    def test_json_format(self, segments: list[SimpleNamespace]) -> None:
        result = _segments_to_translation_response(segments, audio_duration=3.0, response_format="json")
        assert isinstance(result, openai.types.audio.Translation)
        assert result.text == "Translated text."

    def test_verbose_json_format(self, segments: list[SimpleNamespace]) -> None:
        result = _segments_to_translation_response(segments, audio_duration=3.0, response_format="verbose_json")
        assert isinstance(result, openai.types.audio.TranslationVerbose)
        assert result.language == "en"
        assert result.duration == 3.0
        assert len(result.segments) == 1

    def test_vtt_format(self, segments: list[SimpleNamespace]) -> None:
        result = _segments_to_translation_response(segments, audio_duration=3.0, response_format="vtt")
        text, mime = result
        assert mime == "text/vtt"
        assert "WEBVTT" in text

    def test_srt_format(self, segments: list[SimpleNamespace]) -> None:
        result = _segments_to_translation_response(segments, audio_duration=3.0, response_format="srt")
        text, mime = result
        assert mime == "text/plain"
        assert "1\n" in text


class TestIsWhisperCppAvailable:
    def test_available_when_module_importable(self) -> None:
        mock_module = MagicMock()
        with pytest.MonkeyPatch.context() as mp:
            mp.setitem(sys.modules, "pywhispercpp", mock_module)
            mp.setitem(sys.modules, "pywhispercpp.model", mock_module)
            assert is_whisper_cpp_available() is True

    def test_unavailable_when_import_fails(self) -> None:
        with pytest.MonkeyPatch.context() as mp:
            mp.setitem(sys.modules, "pywhispercpp", None)
            mp.setitem(sys.modules, "pywhispercpp.model", None)
            assert is_whisper_cpp_available() is False


class TestWhisperCppConfig:
    def test_defaults(self) -> None:
        from speaches.config import WhisperCppConfig

        config = WhisperCppConfig()
        assert config.gpu_backend == "auto"
        assert config.device_id == 0
        assert config.n_threads == 4

    def test_custom_values(self) -> None:
        from speaches.config import WhisperCppConfig

        config = WhisperCppConfig(gpu_backend="cuda", device_id=1, n_threads=8)
        assert config.gpu_backend == "cuda"
        assert config.device_id == 1
        assert config.n_threads == 8


class TestHandleStreamingTranscriptionRequest:
    def _make_request(self) -> SimpleNamespace:
        from speaches.executors.silero_vad_v5 import VadOptions

        audio = Audio(data=np.zeros(16000, dtype=np.float32), sample_rate=16000)
        return SimpleNamespace(
            audio=audio,
            model="test-model",
            stream=True,
            language="en",
            prompt=None,
            response_format="json",
            timestamp_granularities=[],
            speech_segments=[],
            vad_options=VadOptions(),
        )

    def test_text_done_not_empty_with_generator_segments(self) -> None:
        from speaches.config import WhisperCppConfig

        segments = [_make_segment(0, 200, " Hello"), _make_segment(200, 500, " world.")]

        def transcribe_generator(*_args: object, **_kwargs: object) -> Generator[SimpleNamespace]:
            yield from segments

        manager = WhisperCppModelManager(ttl=-1, whisper_cpp_config=WhisperCppConfig())
        request = self._make_request()

        mock_model = MagicMock()
        mock_model.transcribe = transcribe_generator

        with patch.object(manager, "load_model") as mock_load:
            mock_ctx = MagicMock()
            mock_ctx.__enter__ = MagicMock(return_value=mock_model)
            mock_ctx.__exit__ = MagicMock(return_value=False)
            mock_load.return_value = mock_ctx

            events = list(manager.handle_streaming_transcription_request(request))

        delta_events = [e for e in events if e.type == "transcript.text.delta"]
        done_events = [e for e in events if e.type == "transcript.text.done"]

        assert len(delta_events) == 2
        assert delta_events[0].delta == " Hello"
        assert delta_events[1].delta == " world."

        assert len(done_events) == 1
        assert done_events[0].text == " Hello world."

    def test_text_done_with_single_segment(self) -> None:
        from speaches.config import WhisperCppConfig

        segments = [_make_segment(0, 300, " Test.")]

        def transcribe_generator(*_args: object, **_kwargs: object) -> Generator[SimpleNamespace]:
            yield from segments

        manager = WhisperCppModelManager(ttl=-1, whisper_cpp_config=WhisperCppConfig())
        request = self._make_request()

        mock_model = MagicMock()
        mock_model.transcribe = transcribe_generator

        with patch.object(manager, "load_model") as mock_load:
            mock_ctx = MagicMock()
            mock_ctx.__enter__ = MagicMock(return_value=mock_model)
            mock_ctx.__exit__ = MagicMock(return_value=False)
            mock_load.return_value = mock_ctx

            events = list(manager.handle_streaming_transcription_request(request))

        done_events = [e for e in events if e.type == "transcript.text.done"]
        assert len(done_events) == 1
        assert done_events[0].text == " Test."

    def test_text_done_empty_with_no_segments(self) -> None:
        from speaches.config import WhisperCppConfig

        def transcribe_generator(*_args: object, **_kwargs: object) -> Generator[SimpleNamespace]:
            yield from []

        manager = WhisperCppModelManager(ttl=-1, whisper_cpp_config=WhisperCppConfig())
        request = self._make_request()

        mock_model = MagicMock()
        mock_model.transcribe = transcribe_generator

        with patch.object(manager, "load_model") as mock_load:
            mock_ctx = MagicMock()
            mock_ctx.__enter__ = MagicMock(return_value=mock_model)
            mock_ctx.__exit__ = MagicMock(return_value=False)
            mock_load.return_value = mock_ctx

            events = list(manager.handle_streaming_transcription_request(request))

        delta_events = [e for e in events if e.type == "transcript.text.delta"]
        done_events = [e for e in events if e.type == "transcript.text.done"]

        assert len(delta_events) == 0
        assert len(done_events) == 1
        assert done_events[0].text == ""
