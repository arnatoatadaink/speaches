from __future__ import annotations

from unittest.mock import patch

import pytest

from speaches.config import Config


@pytest.fixture
def minimal_config() -> Config:
    return Config(
        stt_model_ttl=0,
        tts_model_ttl=0,
        vad_model_ttl=0,
        enable_ui=False,
    )


class TestExecutorRegistryCppGracefulDegradation:
    def test_whisper_cpp_excluded_when_unavailable(self, minimal_config: Config) -> None:
        with patch("speaches.executors.shared.registry.is_whisper_cpp_available", return_value=False):
            from speaches.executors.shared.registry import ExecutorRegistry

            registry = ExecutorRegistry(minimal_config)
            stt_names = [e.name for e in registry.transcription]
            assert "whisper_cpp" not in stt_names
            assert "whisper" in stt_names

    def test_whisper_cpp_included_when_available(self, minimal_config: Config) -> None:
        with patch("speaches.executors.shared.registry.is_whisper_cpp_available", return_value=True):
            from speaches.executors.shared.registry import ExecutorRegistry

            registry = ExecutorRegistry(minimal_config)
            stt_names = [e.name for e in registry.transcription]
            assert "whisper_cpp" in stt_names

    def test_whisper_cpp_in_translation_capable(self, minimal_config: Config) -> None:
        with patch("speaches.executors.shared.registry.is_whisper_cpp_available", return_value=True):
            from speaches.executors.shared.registry import ExecutorRegistry

            registry = ExecutorRegistry(minimal_config)
            translation_names = [e.name for e in registry.translation]
            assert "whisper_cpp" in translation_names

    def test_kokoro_cpp_excluded_when_unavailable(self, minimal_config: Config) -> None:
        with patch("speaches.executors.shared.registry.is_kokoro_cpp_available", return_value=False):
            from speaches.executors.shared.registry import ExecutorRegistry

            registry = ExecutorRegistry(minimal_config)
            tts_names = [e.name for e in registry.text_to_speech]
            assert "kokoro_cpp" not in tts_names
            assert "piper" in tts_names
            assert "kokoro" in tts_names

    def test_kokoro_cpp_included_when_available(self, minimal_config: Config) -> None:
        with patch("speaches.executors.shared.registry.is_kokoro_cpp_available", return_value=True):
            from speaches.executors.shared.registry import ExecutorRegistry

            registry = ExecutorRegistry(minimal_config)
            tts_names = [e.name for e in registry.text_to_speech]
            assert "kokoro_cpp" in tts_names

    def test_rebuild_tts_respects_cpp_availability(self, minimal_config: Config) -> None:
        with (
            patch("speaches.executors.shared.registry.is_kokoro_cpp_available", return_value=False),
            patch("speaches.executors.shared.registry.is_whisper_cpp_available", return_value=False),
        ):
            from speaches.executors.shared.registry import ExecutorRegistry

            registry = ExecutorRegistry(minimal_config)
            assert "kokoro_cpp" not in [e.name for e in registry.text_to_speech]

        with (
            patch("speaches.executors.shared.registry.is_kokoro_cpp_available", return_value=True),
            patch("speaches.executors.shared.registry.is_whisper_cpp_available", return_value=False),
        ):
            registry.rebuild_tts(minimal_config)
            assert "kokoro_cpp" in [e.name for e in registry.text_to_speech]

    def test_rebuild_stt_respects_cpp_availability(self, minimal_config: Config) -> None:
        with (
            patch("speaches.executors.shared.registry.is_whisper_cpp_available", return_value=False),
            patch("speaches.executors.shared.registry.is_kokoro_cpp_available", return_value=False),
        ):
            from speaches.executors.shared.registry import ExecutorRegistry

            registry = ExecutorRegistry(minimal_config)
            assert "whisper_cpp" not in [e.name for e in registry.transcription]

        with (
            patch("speaches.executors.shared.registry.is_whisper_cpp_available", return_value=True),
            patch("speaches.executors.shared.registry.is_kokoro_cpp_available", return_value=False),
        ):
            registry.rebuild_stt(minimal_config)
            assert "whisper_cpp" in [e.name for e in registry.transcription]
