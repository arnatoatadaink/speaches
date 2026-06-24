from __future__ import annotations

import asyncio
import json
import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from speaches.download_tracker import DownloadTracker, get_download_tracker

logger = logging.getLogger(__name__)

router = APIRouter(tags=["downloads"])


async def get_tracker() -> DownloadTracker:
    return get_download_tracker()


TrackerDependency = Annotated[DownloadTracker, Depends(get_tracker)]


@router.get("/v1/downloads/progress")
async def stream_download_progress(tracker: TrackerDependency) -> StreamingResponse:
    async def event_generator() -> asyncio.AsyncIterator[str]:
        last_version = -1
        idle_count = 0
        max_idle = 120

        while True:
            current_version = tracker.version
            if current_version != last_version:
                last_version = current_version
                idle_count = 0
                downloads = tracker.get_all()
                data = json.dumps([d.model_dump(mode="json") for d in downloads])
                yield f"data: {data}\n\n"

                active = tracker.get_all_active()
                if not active and last_version > 0:
                    yield 'data: {"done": true}\n\n'
                    break
            else:
                active = tracker.get_all_active()
                if active:
                    idle_count = 0
                else:
                    idle_count += 1
                if idle_count >= max_idle:
                    yield 'data: {"timeout": true}\n\n'
                    break

            await asyncio.sleep(0.25)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/v1/downloads")
def get_downloads(tracker: TrackerDependency) -> list[dict]:
    downloads = tracker.get_all()
    return [d.model_dump(mode="json") for d in downloads]
