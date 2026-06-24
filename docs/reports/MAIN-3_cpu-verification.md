# MAIN-3: speaches CPU 動作確認レポート

**日付**: 2026-06-24
**環境**: WSL2 Linux, CPU only (WHISPER__INFERENCE_DEVICE=cpu)
**ポート**: 8004 (UVICORN_PORT=8004)

## 検証結果サマリ

| # | 検証項目 | 結果 | 備考 |
|---|---------|------|------|
| 1 | uvicorn 起動 | OK | `uv run uvicorn speaches.main:create_app --factory --host 127.0.0.1 --port 8004` |
| 2 | STT (faster-whisper) CPU | OK | Systran/faster-whisper-tiny.en で正確に認識 |
| 3 | TTS (Kokoro ONNX) CPU | OK | PCM 形式で音声生成確認。WAV/MP3 は ffmpeg 未インストールで失敗 |
| 4 | Realtime API (WS) | OK | WebSocket 接続成功、session.created イベント受信 |
| 5 | ConfigManager / ExecutorRegistry | OK | GET /v1/config で MBC 設定が正しく反映 |
| 6 | Gradio WebGUI | OK | HTTP 200、126KB HTML 配信確認 |
| 7 | 設定変更 REST API | OK | GET /v1/config, PUT /v1/config/tts-backend 正常動作 |

## 発見事項

### 1. inference_device=auto での CUDA abort (既知)
- `WHISPER__INFERENCE_DEVICE=auto` (デフォルト) で起動すると、STT リクエスト時に CTranslate2 が CUDA を試みて `cudaMalloc` 失敗 → `abort()` でプロセス全体がクラッシュ
- **回避策**: `WHISPER__INFERENCE_DEVICE=cpu` を明示指定
- **関連**: INFRA-2 (VRAM 推定・制限付きテスト基盤)

### 2. ffmpeg 未インストールで WAV/MP3 変換失敗
- TTS の PCM 以外のフォーマット (wav, mp3, flac, opus, aac) は ffmpeg の subprocess 経由で変換
- ffmpeg がない環境では HTTP 200 を返すが 0 バイト (StreamingResponse が空) — サイレント失敗
- **対策**: ffmpeg のインストール (`sudo apt-get install ffmpeg`)、または起動時に ffmpeg 存在チェックを追加

### 3. エントリポイントなし
- `uv run speaches` は動作しない (`[project.scripts]` 未定義)
- `uv run uvicorn speaches.main:create_app --factory` で起動する必要がある

## 起動コマンド

```bash
UVICORN_PORT=8004 WHISPER__INFERENCE_DEVICE=cpu uv run uvicorn speaches.main:create_app --factory --host 127.0.0.1 --port 8004
```

## 登録済みモデル (起動時自動検出)

- **STT**: Systran/faster-whisper-tiny.en
- **TTS**: speaches-ai/Kokoro-82M-v1.0-ONNX (53 voices)
- **VAD**: silero_vad_v5
