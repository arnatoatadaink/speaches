import json
import logging

import gradio as gr

from speaches.config import Config
from speaches.ui.utils import http_client_from_gradio_req

logger = logging.getLogger(__name__)


def create_settings_tab(
    config: Config,
    api_key_input: gr.Textbox,
    tts_model_controls: gr.Column,
) -> None:
    async def load_config(api_key: str, request: gr.Request) -> tuple[str, gr.Column, str, str, str, str, str, str]:
        http_client = http_client_from_gradio_req(request, config, api_key or None)
        res = await http_client.get("/v1/config")
        res.raise_for_status()
        data = res.json()

        tts = data.get("tts_backend", {})
        tts_api = tts.get("api", {})
        lang_api = data.get("lang_backend", {}).get("api", {})
        whisper_cfg = data.get("whisper", {})
        ort_cfg = data.get("unstable_ort_opts", {})

        tts_backend_val = tts.get("backend", "local")
        return (
            tts_backend_val,
            gr.Column(visible=tts_backend_val == "api"),
            tts_api.get("base_url", ""),
            tts_api.get("model_id", ""),
            lang_api.get("base_url", ""),
            lang_api.get("model_id", ""),
            json.dumps(whisper_cfg, indent=2),
            json.dumps(ort_cfg, indent=2),
        )

    def on_tts_backend_change(backend: str) -> gr.Column:
        return gr.Column(visible=backend == "api")

    async def apply_tts(
        backend: str,
        base_url: str,
        model_id: str,
        tts_api_key: str,
        user_api_key: str,
        request: gr.Request,
    ) -> gr.Column:
        http_client = http_client_from_gradio_req(request, config, user_api_key or None)
        body = {
            "backend": backend,
            "api": {
                "provider": "openai",
                "base_url": base_url,
                "api_key": tts_api_key,
                "model_id": model_id,
            },
        }
        res = await http_client.put("/v1/config/tts-backend", json=body)
        res.raise_for_status()
        gr.Info(f"TTS backend updated to: {backend}")
        is_local = backend == "local"
        return gr.Column(visible=is_local)

    async def apply_lang(
        base_url: str,
        model_id: str,
        lang_api_key: str,
        user_api_key: str,
        request: gr.Request,
    ) -> None:
        http_client = http_client_from_gradio_req(request, config, user_api_key or None)
        body = {
            "backend": "api",
            "api": {
                "provider": "openai",
                "base_url": base_url,
                "api_key": lang_api_key,
                "model_id": model_id,
            },
        }
        res = await http_client.put("/v1/config/lang-backend", json=body)
        res.raise_for_status()
        gr.Info("LANG backend settings updated")

    async def download_model(
        model_id_to_download: str,
        user_api_key: str,
        request: gr.Request,
        progress: gr.Progress = gr.Progress(),
    ) -> str:
        if not model_id_to_download.strip():
            gr.Warning("Please enter a model ID")
            return "No model ID provided"

        model_id_to_download = model_id_to_download.strip()
        http_client = http_client_from_gradio_req(request, config, user_api_key or None)

        progress(0, desc=f"Starting download: {model_id_to_download}")

        res = await http_client.post(
            f"/v1/models/{model_id_to_download}",
            timeout=600,
        )

        if res.status_code == 200:
            return f"Model '{model_id_to_download}' downloaded successfully"
        elif res.status_code == 201:
            return f"Model '{model_id_to_download}' already exists"
        else:
            error_detail = res.text
            return f"Download failed ({res.status_code}): {error_detail}"

    async def poll_download_progress(user_api_key: str, request: gr.Request) -> str:
        http_client = http_client_from_gradio_req(request, config, user_api_key or None)
        try:
            res = await http_client.get("/v1/downloads")
            if res.status_code != 200:
                return "Could not fetch download status"
            downloads = res.json()
            if not downloads:
                return "No active downloads"

            lines = []
            for dl in downloads:
                status = dl.get("status", "unknown")
                mid = dl.get("model_id", "unknown")
                files_done = dl.get("files_completed", 0)
                files_total = dl.get("files_total", 0)

                if status == "in_progress":
                    if files_total > 0:
                        lines.append(f"[downloading] {mid}: {files_done}/{files_total} files")
                    else:
                        lines.append(f"[downloading] {mid}: starting...")
                elif status == "completed":
                    lines.append(f"[completed] {mid}: {files_done} files downloaded")
                elif status == "failed":
                    error = dl.get("error", "unknown error")
                    lines.append(f"[failed] {mid}: {error}")
                else:
                    lines.append(f"[{status}] {mid}")

            return "\n".join(lines)
        except Exception:
            logger.exception("Failed to poll download progress")
            return "Error fetching download status"

    with gr.Tab(label="Settings") as tab:
        gr.Markdown("## TTS Backend")
        tts_backend_radio = gr.Radio(
            choices=["local", "api"],
            value=config.tts_backend.backend,
            label="Backend",
            info="'local' uses locally loaded TTS models. 'api' forwards requests to an external API.",
        )

        with gr.Column(visible=config.tts_backend.backend == "api") as tts_api_section:
            tts_base_url = gr.Textbox(
                label="API Base URL",
                placeholder="https://api.openai.com/v1",
            )
            tts_model_id = gr.Textbox(
                label="Model ID",
                placeholder="tts-1",
                info="Model ID sent to the external API. Leave blank to forward the client-specified model.",
            )
            tts_api_key_field = gr.Textbox(
                label="API Key",
                type="password",
                placeholder="Enter API key",
                info="Not pre-filled for security. Must be provided on each Apply.",
            )

        tts_apply_btn = gr.Button("Apply TTS Settings", variant="primary")

        tts_backend_radio.change(
            on_tts_backend_change,
            inputs=[tts_backend_radio],
            outputs=[tts_api_section],
        )

        tts_apply_btn.click(
            apply_tts,
            inputs=[tts_backend_radio, tts_base_url, tts_model_id, tts_api_key_field, api_key_input],
            outputs=[tts_model_controls],
        )

        gr.Markdown("---")

        gr.Markdown("## LANG Backend (Chat Completion)")
        lang_base_url = gr.Textbox(
            label="API Base URL",
            placeholder="http://localhost:11434/v1",
        )
        lang_model_id = gr.Textbox(
            label="Model ID",
            placeholder="",
            info="Model ID for chat completions. Leave blank to use the default.",
        )
        lang_api_key_field = gr.Textbox(
            label="API Key",
            type="password",
            placeholder="Enter API key",
            info="Not pre-filled for security. Must be provided on each Apply.",
        )

        lang_apply_btn = gr.Button("Apply LANG Settings", variant="primary")

        lang_apply_btn.click(
            apply_lang,
            inputs=[lang_base_url, lang_model_id, lang_api_key_field, api_key_input],
        )

        gr.Markdown("---")

        gr.Markdown("## Model Downloads")
        with gr.Row():
            download_model_input = gr.Textbox(
                label="Model ID",
                placeholder="e.g. Systran/faster-whisper-small",
                scale=3,
            )
            download_btn = gr.Button("Download", variant="primary", scale=1)
        download_status = gr.Textbox(label="Download Status", interactive=False)
        refresh_downloads_btn = gr.Button("Refresh Progress", variant="secondary", size="sm")

        download_btn.click(
            download_model,
            inputs=[download_model_input, api_key_input],
            outputs=[download_status],
        )

        refresh_downloads_btn.click(
            poll_download_progress,
            inputs=[api_key_input],
            outputs=[download_status],
        )

        gr.Markdown("---")

        gr.Markdown("## STT Settings (Read-only)")
        gr.Markdown("STT uses local inference only. Configuration is set via environment variables.")
        whisper_display = gr.Code(label="WhisperConfig", language="json", interactive=False)
        ort_display = gr.Code(label="OrtOptions", language="json", interactive=False)

        tab.select(
            load_config,
            inputs=[api_key_input],
            outputs=[
                tts_backend_radio,
                tts_api_section,
                tts_base_url,
                tts_model_id,
                lang_base_url,
                lang_model_id,
                whisper_display,
                ort_display,
            ],
        )
