import logging
from typing import Any

from fastapi import APIRouter

from speaches.config import LangBackendConfig, TtsBackendConfig
from speaches.dependencies import ConfigManagerDependency

logger = logging.getLogger(__name__)

router = APIRouter(tags=["config"])


@router.get("/v1/config")
def get_effective_config(config_manager: ConfigManagerDependency) -> dict[str, Any]:
    return config_manager.effective_config.model_dump(mode="json")


@router.put("/v1/config/tts-backend")
def update_tts_backend(body: TtsBackendConfig, config_manager: ConfigManagerDependency) -> dict[str, Any]:
    config_manager.update_tts_backend(body)
    logger.info(f"TTS backend updated to: {body.backend}")
    return config_manager.effective_config.model_dump(mode="json")


@router.put("/v1/config/lang-backend")
def update_lang_backend(body: LangBackendConfig, config_manager: ConfigManagerDependency) -> dict[str, Any]:
    config_manager.update_lang_backend(body)
    logger.info(f"LANG backend updated to: {body.backend}")
    return config_manager.effective_config.model_dump(mode="json")
