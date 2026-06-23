# model-backend-config 設計判断記録

日付: 2026-06-21
前提: `model-backend-config-review.md` のレビュー結果に基づく判断

---

## upstream 調査結果

upstream (`speaches-ai/speaches` master) の `config.py` を確認した。

### デバイス設定 (upstream)

upstream にはバックエンド切替機構 (`TaskBackendConfig`, `LocalBackendConfig` 等) は存在しない。
デバイス設定は以下のエンジン固有パラメータのみ:

| 設定 | 対象エンジン | 用途 |
|------|-------------|------|
| `WhisperConfig.inference_device: Device` | Whisper (CTranslate2) | CPU/CUDA/auto |
| `OrtOptions` (exclude_providers, provider_priority, provider_opts) | ONNX Runtime (Parakeet/Kokoro/Piper) | ExecutionProvider 制御 |

統一的な `device` フィールドは存在しない。各エンジンが固有のデバイス制御機構を持つ。

### Chat Completion 設定 (upstream)

upstream は以下のみ:

```python
chat_completion_base_url: str = "http://localhost:11434/v1"
chat_completion_api_key: SecretStr = SecretStr("cant-be-empty")
```

`lang_backend` は存在しない。CI (`test.yaml` L49-50) で `CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` 環境変数を使用中。

### 命名 (upstream)

upstream は `type Device = Literal["cpu", "cuda", "auto"]` を使用。`DeviceType` ではない。
API STT/TTS Handler クラスは upstream には存在しない (フォーク側の新規実装)。

---

## 各論の判断

### 重複 1.1: デバイス設定の二重化

**判断: 選択肢2 — `LocalBackendConfig.device` を削除**

理由:
- STT は Whisper を任意選択し、`WhisperConfig.inference_device` でローカルPC の
  ROCm/Vulkan/CUDA を指定する。upstream も同じ構造
- TTS は Kokoro 等の事前準備モデルを使用し、`OrtOptions` でデバイス制御する。
  STT と同じアプローチ
- TTS は将来 VoiceVox に API 経由で接続する構想もあり、その場合は
  `tts_backend.backend="api"` + `tts_backend.api.base_url` で対応可能
- `LocalBackendConfig.device` はログ出力のみで推論に未反映の状態であり、
  既存のエンジン固有設定と重複している

**対応**: `LocalBackendConfig` から `device` フィールドを削除。設計書 Section 3.1 を修正。

### 重複 1.2: Chat Completion 設定の二重化

**判断: 旧フィールドを削除し `lang_backend` に統一**

理由:
- `lang_backend.api` は既に実装済みで実際の API クライアント構築に使用されている
- `_sync_chat_completion_to_lang_backend` バリデータでブリッジしているが、
  規定の実装パラメータに合わせて整理する方針

**対応**:
- `chat_completion_base_url` / `chat_completion_api_key` フィールドを削除
- `_sync_chat_completion_to_lang_backend` バリデータを削除
- `.github/workflows/test.yaml` L49-50 の環境変数を
  `LANG_BACKEND__API__BASE_URL` / `LANG_BACKEND__API__API_KEY` に変更

### 矛盾 2.1: 命名の不一致

**判断: 実装側を設計書に一括変換で合わせる**

名前以外の実装と仕様に実質的な矛盾はないことを確認済み。

| 変換元 (実装) | 変換先 (設計書) | 影響ファイル |
|--------------|----------------|-------------|
| `type Device` | `type DeviceType` | `config.py` (定義 + `WhisperConfig.inference_device`) |
| `class ApiSttHandler` | `class ApiSttExecutor` | `api_stt.py`, `registry.py`, `stt.py` |
| `class ApiTtsHandler` | `class ApiTtsExecutor` | `api_tts.py`, `registry.py`, `speech.py` |

プロパティ名 (`stt_api_handler` / `tts_api_handler`) も合わせて
`stt_api_executor` / `tts_api_executor` に変換する。

### 矛盾 2.2: 未決定事項

**判断: TODO として先送り**

ストリーミングの方式が定まるまで実装しない。
設計書 Section 5 の既決定項目 (`config_overrides.json` パス、ストリーミング非対応) は
次の設計整理で Section 5 から除外する。

### 矛盾 2.3: フェーズ番号と実装の対応ずれ

**判断: 既存実装の調査不足による手戻りを認識**

Phase 5 の MBC-14 の一部で作業を停止し、既存実装の調査と設計の調整中。
次セッションで対応する。

---

## Section 4 判断ポイントの決定

| ポイント | 決定 |
|---------|------|
| A. デバイス設定の二重化 | 選択肢2: `LocalBackendConfig.device` を削除 |
| B. Chat Completion 旧フィールド | 旧フィールドを削除し `lang_backend` に統一 |
| C. MBC-15 モデル再ロード | 未決定 (次セッション以降) |
| D. 命名の統一方向 | 実装を設計書に合わせる (`Device`→`DeviceType`, `Handler`→`Executor`) |
| E. Section 5 整理 | 既決定項目を除外、残りの優先度を見直し |

---

## 次セッションの方針

既存実装を十分に調査せずに進めた結果、手戻りが発生した。
以下の方針で次セッションに臨む:

1. **設計整理**: 本レポートの判断に基づき `model-backend-config.md` を更新
2. **バックアップ**: 現在の実装状態をブランチまたはタグで保存
3. **ロールバック**: Phase 5 (MBC-14) の問題箇所をロールバック
4. **再実装**: fork したソースから、調査結果を踏まえた適切な実装を行う

特に Section 4-C (MBC-15: 設定変更時のモデル再ロード) は、
既存の `rebuild_stt()` / `rebuild_tts()` インフラを活かしつつ、
適切な粒度で再実装する。
