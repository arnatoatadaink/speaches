from __future__ import annotations

import logging
import threading
import time
from typing import Any, Self

from pydantic import BaseModel

logger = logging.getLogger(__name__)


class DownloadStatus:
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class DownloadProgress(BaseModel):
    model_id: str
    status: str = DownloadStatus.PENDING
    files_completed: int = 0
    files_total: int = 0
    started_at: float = 0.0
    completed_at: float | None = None
    error: str | None = None


class TrackedTqdm:
    def __init__(self, tracker: DownloadTracker, model_id: str) -> None:
        self._tracker = tracker
        self._model_id = model_id
        self._lock = threading.Lock()

    def __call__(self, *args: Any, **kwargs: Any) -> _TqdmProgressBar:
        return _TqdmProgressBar(self._tracker, self._model_id, *args, **kwargs)

    def get_lock(self) -> threading.Lock:
        return self._lock

    def set_lock(self, lock: threading.Lock) -> None:
        self._lock = lock


class _TqdmProgressBar:
    def __init__(
        self,
        tracker: DownloadTracker,
        model_id: str,
        iterable: Any = None,
        desc: str | None = None,
        total: float | None = None,
        **_kwargs: Any,
    ) -> None:
        self._tracker = tracker
        self._model_id = model_id
        self._iterable = iterable
        self._desc = desc or ""
        self._total = int(total) if total is not None else 0
        self._n = 0

        if self._total > 0:
            self._tracker.set_files_total(self._model_id, self._total)

    def __iter__(self) -> Any:
        if self._iterable is None:
            return
        for item in self._iterable:
            yield item
            self.update(1)
        self.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def update(self, n: int = 1) -> None:
        self._n += n
        if self._total > 0:
            self._tracker.update_files_completed(self._model_id, self._n)

    def close(self) -> None:
        pass

    def set_description(self, desc: str | None = None, **_kwargs: Any) -> None:
        if desc is not None:
            self._desc = desc

    def set_postfix_str(self, s: str = "", **_kwargs: Any) -> None:
        pass

    def refresh(self) -> None:
        pass

    @property
    def n(self) -> int:
        return self._n

    @n.setter
    def n(self, value: int) -> None:
        self._n = value

    @property
    def total(self) -> float | None:
        return self._total

    @total.setter
    def total(self, value: float | None) -> None:
        self._total = int(value) if value is not None else 0

    def display(self, msg: str | None = None, pos: int | None = None) -> None:
        pass

    def clear(self, nolock: bool = False) -> None:
        pass

    def reset(self, total: float | None = None) -> None:
        self._n = 0
        if total is not None:
            self._total = int(total)


class DownloadTracker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._downloads: dict[str, DownloadProgress] = {}
        self._version = 0

    @property
    def version(self) -> int:
        return self._version

    def start_download(self, model_id: str) -> TrackedTqdm:
        with self._lock:
            existing = self._downloads.get(model_id)
            if existing is not None and existing.status == DownloadStatus.IN_PROGRESS:
                raise ValueError(f"Download already in progress for model: {model_id}")
            self._downloads[model_id] = DownloadProgress(
                model_id=model_id,
                status=DownloadStatus.IN_PROGRESS,
                started_at=time.time(),
            )
            self._version += 1
        logger.info(f"Download started: {model_id}")
        return TrackedTqdm(self, model_id)

    def complete_download(self, model_id: str) -> None:
        with self._lock:
            if model_id in self._downloads:
                progress = self._downloads[model_id]
                self._downloads[model_id] = progress.model_copy(
                    update={
                        "status": DownloadStatus.COMPLETED,
                        "completed_at": time.time(),
                    }
                )
                self._version += 1
        logger.info(f"Download completed: {model_id}")

    def fail_download(self, model_id: str, error: str) -> None:
        with self._lock:
            if model_id in self._downloads:
                progress = self._downloads[model_id]
                self._downloads[model_id] = progress.model_copy(
                    update={
                        "status": DownloadStatus.FAILED,
                        "completed_at": time.time(),
                        "error": error,
                    }
                )
                self._version += 1
        logger.info(f"Download failed: {model_id} - {error}")

    def set_files_total(self, model_id: str, total: int) -> None:
        with self._lock:
            if model_id in self._downloads:
                self._downloads[model_id] = self._downloads[model_id].model_copy(update={"files_total": total})
                self._version += 1

    def update_files_completed(self, model_id: str, files_completed: int) -> None:
        with self._lock:
            if model_id in self._downloads:
                self._downloads[model_id] = self._downloads[model_id].model_copy(
                    update={"files_completed": files_completed}
                )
                self._version += 1

    def get_progress(self, model_id: str) -> DownloadProgress | None:
        with self._lock:
            return self._downloads.get(model_id)

    def get_all_active(self) -> list[DownloadProgress]:
        with self._lock:
            return [
                p for p in self._downloads.values() if p.status in (DownloadStatus.PENDING, DownloadStatus.IN_PROGRESS)
            ]

    def get_all(self) -> list[DownloadProgress]:
        with self._lock:
            return list(self._downloads.values())

    def cleanup_completed(self, max_age_seconds: float = 300) -> None:
        now = time.time()
        with self._lock:
            to_remove = [
                model_id
                for model_id, p in self._downloads.items()
                if p.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED)
                and p.completed_at is not None
                and now - p.completed_at > max_age_seconds
            ]
            for model_id in to_remove:
                del self._downloads[model_id]


_download_tracker: DownloadTracker | None = None


def get_download_tracker() -> DownloadTracker:
    global _download_tracker  # noqa: PLW0603
    if _download_tracker is None:
        _download_tracker = DownloadTracker()
    return _download_tracker
