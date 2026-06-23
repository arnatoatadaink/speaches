from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Generator

    from speaches.hf_utils import HfModelFilter

from speaches.api_types import Model


class ModelRegistry[ModelT: Model, ModelFilesT]:
    def __init__(self, hf_model_filter: HfModelFilter) -> None:
        self.hf_model_filter = hf_model_filter

    def list_remote_models(self) -> Generator[ModelT, None]: ...
    def list_local_models(self) -> Generator[ModelT, None]: ...
    def get_model(self, model_id: str) -> ModelT: ...
    def get_model_files(self, model_id: str) -> ModelFilesT: ...
    def download_model_files(self, model_id: str, *, tqdm_class: type[Any] | None = None) -> None: ...
    def download_model_files_if_not_exist(self, model_id: str, *, tqdm_class: type[Any] | None = None) -> bool:
        try:
            self.get_model_files(model_id)
        except Exception:  # noqa: BLE001
            self.download_model_files(model_id, tqdm_class=tqdm_class)
            return True
        return False
