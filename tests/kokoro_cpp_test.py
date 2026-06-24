from __future__ import annotations

from pathlib import Path
import platform
import subprocess
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from speaches.executors.kokoro_cpp import (
    SAMPLE_RATE,
    KokoroCppModelManager,
    _find_model_file,
    _find_voices_dir,
    _resolve_gpu_backend,
    _synthesize_via_subprocess,
    is_kokoro_cpp_available,
)


class TestFindModelFile:
    def test_gguf_found(self) -> None:
        files = [Path("/models/model.gguf")]
        assert _find_model_file(files) == Path("/models/model.gguf")

    def test_bin_found(self) -> None:
        files = [Path("/models/model.bin")]
        assert _find_model_file(files) == Path("/models/model.bin")

    def test_onnx_found(self) -> None:
        files = [Path("/models/model.onnx")]
        assert _find_model_file(files) == Path("/models/model.onnx")

    def test_gguf_preferred_over_bin(self) -> None:
        files = [Path("/models/model.bin"), Path("/models/model.gguf")]
        assert _find_model_file(files) == Path("/models/model.gguf")

    def test_bin_preferred_over_onnx(self) -> None:
        files = [Path("/models/model.onnx"), Path("/models/model.bin")]
        assert _find_model_file(files) == Path("/models/model.bin")

    def test_readme_stem_excluded(self) -> None:
        files = [Path("/models/README.gguf"), Path("/models/model.gguf")]
        assert _find_model_file(files) == Path("/models/model.gguf")

    def test_readme_only_raises(self) -> None:
        files = [Path("/models/README.gguf")]
        with pytest.raises(FileNotFoundError, match=r"No kokoro\.cpp model file"):
            _find_model_file(files)

    def test_empty_list_raises(self) -> None:
        with pytest.raises(FileNotFoundError, match=r"No kokoro\.cpp model file"):
            _find_model_file([])

    def test_unsupported_extension_only_raises(self) -> None:
        files = [Path("/models/model.txt"), Path("/models/model.safetensors")]
        with pytest.raises(FileNotFoundError, match=r"No kokoro\.cpp model file"):
            _find_model_file(files)


class TestFindVoicesDir:
    def test_voices_dir_found(self) -> None:
        files = [
            Path("/models/voices/af_heart.bin"),
            Path("/models/voices/af_nova.bin"),
            Path("/models/model.gguf"),
        ]
        assert _find_voices_dir(files) == Path("/models/voices")

    def test_no_voices_dir(self) -> None:
        files = [Path("/models/model.gguf"), Path("/models/config.json")]
        assert _find_voices_dir(files) is None

    def test_non_bin_in_voices_dir_ignored(self) -> None:
        files = [Path("/models/voices/readme.txt")]
        assert _find_voices_dir(files) is None

    def test_empty_list(self) -> None:
        assert _find_voices_dir([]) is None


class TestIsKokoroCppAvailable:
    def test_available_when_binary_exists(self) -> None:
        with patch("speaches.executors.kokoro_cpp.shutil.which", return_value="/usr/bin/tts-cli"):
            assert is_kokoro_cpp_available() is True

    def test_unavailable_when_binary_missing(self) -> None:
        with patch("speaches.executors.kokoro_cpp.shutil.which", return_value=None):
            assert is_kokoro_cpp_available() is False


class TestResolveGpuBackend:
    def test_auto_on_darwin(self) -> None:
        with patch.object(platform, "system", return_value="Darwin"):
            assert _resolve_gpu_backend("auto") == "metal"

    def test_auto_on_linux(self) -> None:
        with patch.object(platform, "system", return_value="Linux"):
            assert _resolve_gpu_backend("auto") == "cpu"

    def test_auto_on_windows(self) -> None:
        with patch.object(platform, "system", return_value="Windows"):
            assert _resolve_gpu_backend("auto") == "cpu"

    def test_metal_on_darwin(self) -> None:
        with patch.object(platform, "system", return_value="Darwin"):
            assert _resolve_gpu_backend("metal") == "metal"

    def test_metal_on_linux_falls_back(self) -> None:
        with patch.object(platform, "system", return_value="Linux"):
            assert _resolve_gpu_backend("metal") == "cpu"

    def test_cpu_passthrough(self) -> None:
        assert _resolve_gpu_backend("cpu") == "cpu"


class TestSynthesizeViaSubprocess:
    def test_success(self) -> None:
        audio_data = np.zeros(24000, dtype=np.float32)
        mock_result = MagicMock()
        mock_result.returncode = 0

        with (
            patch("speaches.executors.kokoro_cpp.subprocess.run", return_value=mock_result) as mock_run,
            patch("speaches.executors.kokoro_cpp.sf.read", return_value=(audio_data, SAMPLE_RATE)),
        ):
            result_data, result_sr = _synthesize_via_subprocess(
                model_path="/models/model.gguf",
                text="Hello world",
                voice="af_heart",
                n_threads=4,
                gpu_backend="cpu",
            )
            np.testing.assert_array_equal(result_data, audio_data)
            assert result_sr == SAMPLE_RATE
            call_args = mock_run.call_args
            cmd = call_args[0][0]
            assert "tts-cli" in cmd[0]
            assert "--model-path" in cmd
            assert "--use-metal" not in cmd

    def test_metal_flag_added(self) -> None:
        audio_data = np.zeros(24000, dtype=np.float32)
        mock_result = MagicMock()
        mock_result.returncode = 0

        with (
            patch("speaches.executors.kokoro_cpp.subprocess.run", return_value=mock_result) as mock_run,
            patch("speaches.executors.kokoro_cpp.sf.read", return_value=(audio_data, SAMPLE_RATE)),
        ):
            _synthesize_via_subprocess(
                model_path="/models/model.gguf",
                text="Hello",
                voice="af_heart",
                n_threads=4,
                gpu_backend="metal",
            )
            cmd = mock_run.call_args[0][0]
            assert "--use-metal" in cmd

    def test_nonzero_returncode_raises(self) -> None:
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = "some error"

        with (
            patch("speaches.executors.kokoro_cpp.subprocess.run", return_value=mock_result),
            pytest.raises(RuntimeError, match="tts-cli failed"),
        ):
            _synthesize_via_subprocess(
                model_path="/models/model.gguf",
                text="Hello",
                voice="af_heart",
                n_threads=4,
                gpu_backend="cpu",
            )

    def test_timeout_propagates(self) -> None:
        with (
            patch(
                "speaches.executors.kokoro_cpp.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd="tts-cli", timeout=120),
            ),
            pytest.raises(subprocess.TimeoutExpired),
        ):
            _synthesize_via_subprocess(
                model_path="/models/model.gguf",
                text="Hello",
                voice="af_heart",
                n_threads=4,
                gpu_backend="cpu",
            )

    def test_sample_rate_mismatch_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        audio_data = np.zeros(22050, dtype=np.float32)
        mock_result = MagicMock()
        mock_result.returncode = 0

        with (
            patch("speaches.executors.kokoro_cpp.subprocess.run", return_value=mock_result),
            patch("speaches.executors.kokoro_cpp.sf.read", return_value=(audio_data, 22050)),
        ):
            import logging

            with caplog.at_level(logging.WARNING):
                _result_data, result_sr = _synthesize_via_subprocess(
                    model_path="/models/model.gguf",
                    text="Hello",
                    voice="af_heart",
                    n_threads=4,
                    gpu_backend="cpu",
                )
            assert result_sr == 22050
            assert "sample rate" in caplog.text.lower()


def _make_mock_model_path() -> MagicMock:
    model_path = MagicMock()
    model_path.model_files.model = Path("/models/model.gguf")
    return model_path


class TestKokoroCppModelManagerHandleSpeechRequest:
    def test_handle_speech_request_yields_audio(self) -> None:
        from speaches.config import KokoroCppConfig
        from speaches.executors.shared.handler_protocol import SpeechRequest

        audio_data = np.zeros(24000, dtype=np.float32)
        model_path = _make_mock_model_path()

        manager = KokoroCppModelManager(ttl=-1, kokoro_cpp_config=KokoroCppConfig())
        request = SpeechRequest(model="test-model", voice="af_heart", text="Hello world", speed=1.0)

        mock_sdm = MagicMock()
        mock_sdm.__enter__ = MagicMock(return_value=model_path)
        mock_sdm.__exit__ = MagicMock(return_value=False)

        with (
            patch.object(manager, "load_model", return_value=mock_sdm),
            patch(
                "speaches.executors.kokoro_cpp._synthesize_via_subprocess",
                return_value=(audio_data, SAMPLE_RATE),
            ),
        ):
            results = list(manager.handle_speech_request(request))
            assert len(results) == 1
            np.testing.assert_array_equal(results[0].data, audio_data)
            assert results[0].sample_rate == SAMPLE_RATE

    def test_speed_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        import logging

        from speaches.config import KokoroCppConfig
        from speaches.executors.shared.handler_protocol import SpeechRequest

        audio_data = np.zeros(24000, dtype=np.float32)
        model_path = _make_mock_model_path()

        manager = KokoroCppModelManager(ttl=-1, kokoro_cpp_config=KokoroCppConfig())
        request = SpeechRequest(model="test-model", voice="af_heart", text="Hello", speed=1.5)

        mock_sdm = MagicMock()
        mock_sdm.__enter__ = MagicMock(return_value=model_path)
        mock_sdm.__exit__ = MagicMock(return_value=False)

        with (
            patch.object(manager, "load_model", return_value=mock_sdm),
            patch(
                "speaches.executors.kokoro_cpp._synthesize_via_subprocess",
                return_value=(audio_data, SAMPLE_RATE),
            ),
            caplog.at_level(logging.WARNING),
        ):
            list(manager.handle_speech_request(request))
            assert "speed" in caplog.text.lower()


class TestKokoroCppConfig:
    def test_defaults(self) -> None:
        from speaches.config import KokoroCppConfig

        config = KokoroCppConfig()
        assert config.gpu_backend == "auto"
        assert config.n_threads == 4

    def test_custom_values(self) -> None:
        from speaches.config import KokoroCppConfig

        config = KokoroCppConfig(gpu_backend="metal", n_threads=8)
        assert config.gpu_backend == "metal"
        assert config.n_threads == 8
