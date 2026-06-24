from __future__ import annotations

from unittest.mock import MagicMock, patch

from speaches.executors.whisper import resolve_ctranslate2_device


class TestResolveCpuDevice:
    def test_cpu_returns_cpu(self) -> None:
        assert resolve_ctranslate2_device("cpu") == "cpu"

    def test_cpu_skips_cuda_check(self) -> None:
        with patch("speaches.executors.whisper.ctranslate2") as mock_ct2:
            resolve_ctranslate2_device("cpu")
            mock_ct2.get_cuda_device_count.assert_not_called()


class TestResolveNoCudaDevices:
    @patch("speaches.executors.whisper.ctranslate2")
    def test_auto_falls_back_to_cpu(self, mock_ct2: MagicMock) -> None:
        mock_ct2.get_cuda_device_count.return_value = 0
        assert resolve_ctranslate2_device("auto") == "cpu"

    @patch("speaches.executors.whisper.ctranslate2")
    def test_cuda_falls_back_to_cpu(self, mock_ct2: MagicMock) -> None:
        mock_ct2.get_cuda_device_count.return_value = 0
        assert resolve_ctranslate2_device("cuda") == "cpu"


class TestResolveCudaVramCheck:
    @patch("speaches.executors.whisper.ctranslate2")
    def test_sufficient_vram_returns_cuda(self, mock_ct2: MagicMock) -> None:
        mock_ct2.get_cuda_device_count.return_value = 1
        mock_torch = MagicMock()
        mock_torch.cuda.mem_get_info.return_value = (500 * 1024 * 1024, 8000 * 1024 * 1024)
        with patch.dict("sys.modules", {"torch": mock_torch}):
            assert resolve_ctranslate2_device("auto") == "cuda"

    @patch("speaches.executors.whisper.ctranslate2")
    def test_insufficient_vram_falls_back_to_cpu(self, mock_ct2: MagicMock) -> None:
        mock_ct2.get_cuda_device_count.return_value = 1
        mock_torch = MagicMock()
        mock_torch.cuda.mem_get_info.return_value = (50 * 1024 * 1024, 8000 * 1024 * 1024)
        with patch.dict("sys.modules", {"torch": mock_torch}):
            assert resolve_ctranslate2_device("auto") == "cpu"

    @patch("speaches.executors.whisper.ctranslate2")
    def test_torch_import_error_falls_through_to_cuda(self, mock_ct2: MagicMock) -> None:
        mock_ct2.get_cuda_device_count.return_value = 1
        with patch.dict("sys.modules", {"torch": None}):
            assert resolve_ctranslate2_device("auto") == "cuda"

    @patch("speaches.executors.whisper.ctranslate2")
    def test_vram_check_exception_falls_back_to_cpu(self, mock_ct2: MagicMock) -> None:
        mock_ct2.get_cuda_device_count.return_value = 1
        mock_torch = MagicMock()
        mock_torch.cuda.mem_get_info.side_effect = RuntimeError("CUDA error")
        with patch.dict("sys.modules", {"torch": mock_torch}):
            assert resolve_ctranslate2_device("auto") == "cpu"

    @patch("speaches.executors.whisper.ctranslate2")
    def test_device_index_list_uses_first(self, mock_ct2: MagicMock) -> None:
        mock_ct2.get_cuda_device_count.return_value = 2
        mock_torch = MagicMock()
        mock_torch.cuda.mem_get_info.return_value = (1000 * 1024 * 1024, 8000 * 1024 * 1024)
        with patch.dict("sys.modules", {"torch": mock_torch}):
            resolve_ctranslate2_device("auto", device_index=[1, 2])
            mock_torch.cuda.mem_get_info.assert_called_once_with(1)
