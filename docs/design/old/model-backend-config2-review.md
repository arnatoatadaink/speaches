# model-backend-config2.md 設計レビュー: 重複と矛盾の分析

日付: 2026-06-22
対象: `docs/design/model-backend-config2.md` (v2 設計書)
比較対象: 現行コード (fork 元のクリーンな状態) + v1 設計書群

---

## 前提

現在のコードベースは fork 元 (`speaches-ai/speaches`) のクリーンな状態であり、
v1 設計で実装されたバックエンド切替機構 (`TaskBackendConfig`, `ApiSttHandler`, `config_overrides.json` 等)
は全てロールバック済み。grep で確認:

- `TaskBackendConfig`, `LocalBackendConfig`, `ApiBackendConfig`, `stt_backend`, `tts_backend`, `lang_backend` → ヒットなし
- `clear_caches`, `rebuild_stt`, `rebuild_tts` → ヒットなし
- `config_overrides` → ヒットなし

v2 設計書はこのクリーンな状態からの再実装リファレンスとして書かれている。

---

## 1. v1 の問題が正しく解消されているか

### 1.1 デバイス設定の二重化 → 解消済み

v1 では `LocalBackendConfig.device` を追加したが、実際の推論には反映されず
`WhisperConfig.inference_device` / `OrtOptions` と二重化していた。

v2 Section 3.1 では `LocalBackendConfig` から `device` フィールドを削除し、
「デバイス制御はエンジン固有の設定で行う」と明記。upstream の構造と一致しており正しい。

### 1.2 命名の方向性 → 意図的に v1 decisions を覆している (妥当)

v1 decisions doc は「実装を設計書に合わせる (`Handler` → `Executor`, `Device` → `DeviceType`)」と決定したが、
v2 は逆に `Handler` 命名を採用し、`Device` を維持:

| v1 decisions | v2 設計 | v2 の理由 |
|---|---|---|
| `ApiSttExecutor` | `ApiSttHandler` | `Executor` はローカル推論ラッパーであり、API 転送とは性質が異なる。既存 `*Handler` Protocol に準拠 |
| `DeviceType` | `Device` | upstream と同一 |

v2 の判断は妥当。v1 review でも「Handler の方が実態に合っている」と評価されており、v2 はその評価を反映。

### 1.3 `clear_caches` / `rebuild_stt` / `rebuild_tts` → 正しく新規扱い

v1 review doc は「インフラは既に揃っている」と記載していたが、
現在のコードにはこれらの関数は存在しない (ロールバック済み)。
v2 Section 3.5.2 はこれらを「必要なインフラ (新規実装)」と明記しており、
現在のコードベースの実態と一致。

---

## 2. Section 2 (現行コードの構造) の正確性

### 2.1 ExecutorRegistry テーブルの不足 (軽微)

v2 Section 2.2 の Executor テーブルは 5 件:

| 記載あり | 記載なし |
|----------|----------|
| `_whisper_executor` (ASR) | `_wespeaker_speaker_embedding_executor` (speaker-embedding) |
| `_parakeet_executor` (ASR) | `_pyannote_diarization_executor` (speaker-diarization) |
| `_piper_executor` (TTS) | |
| `_kokoro_executor` (TTS) | |
| `_vad_executor` (VAD) | |

実際の `registry.py` には 7 件の Executor が存在する。
STT/TTS/LANG のバックエンド切替には直接関係しないが、Section 2 は「現行コードの構造」を
記述する部分であり、正確性のため追記が望ましい。

### 2.2 Config のフィールド記述 (正確)

Section 2.1 の `Config` 抜粋は `config.py` の実態と一致。
`chat_completion_base_url`, `chat_completion_api_key` の存在も正しく記述されている。

### 2.3 Handler Protocol の記述 (正確)

Section 2.4 の Protocol 一覧は `handler_protocol.py` の実態と一致。

### 2.4 ルーター構造 (正確)

Section 2.5 のルーター構造は実態と一致:
- `routers/stt.py` → `ExecutorRegistryDependency` 経由でローカル Executor を使用
- `routers/speech.py` → 同上
- `routers/chat.py` → `CompletionClientDependency` 経由で外部 LLM API に転送

---

## 3. v2 の提案する変更と既存コードの矛盾

### 3.1 `chat_completion_*` 削除のスコープ不足 (重要)

v2 Section 3.2.1 は `chat_completion_base_url` / `chat_completion_api_key` の削除を提案し、
以下の 3 つの対応を記載:

1. フィールドの削除
2. `get_completion_client()` の参照変更
3. CI 環境変数の更新

しかし、実際にこれらのフィールドを参照しているのは以下の **5 箇所** であり、
設計書の対応は **2 箇所を見落としている**:

| 参照箇所 | v2 で言及 | 影響 |
|----------|:---------:|------|
| `config.py:121-122` (フィールド定義) | YES | 削除対象 |
| `dependencies.py:130-131` (`get_completion_client`) | YES | `lang_backend.api` に変更 |
| `.github/workflows/test.yaml` (CI 環境変数) | YES | `LANG_BACKEND__API__*` に変更 |
| **`ui/tabs/audio_chat.py:252-253`** (`update_chat_model_dropdown`) | **NO** | フィールド削除で実行時エラー |
| **`tests/conftest.py:37-38` + `tests/realtime_api_test.py` (8箇所)** | **NO** | `Config(...)` 構築で即座にエラー |

特に `ui/tabs/audio_chat.py` はランタイムコードであり、
`update_chat_model_dropdown()` 内で `config.chat_completion_base_url` / `config.chat_completion_api_key` を
直接参照して `AsyncOpenAI` クライアントを構築している。Phase 1 でフィールド削除すると壊れる。

**推奨**: Section 3.2.1 の対応リストに以下を追加:
- `ui/tabs/audio_chat.py` の `update_chat_model_dropdown()` を `lang_backend.api` 参照に変更
- `tests/conftest.py` と `tests/realtime_api_test.py` の `Config(...)` 構築を更新

### 3.2 API バックエンド時のストリーミング拒否が未規定 (軽微)

v2 Section 5 で「API バックエンド使用時のストリーミング対応 (現時点では非対応とする)」と記載。
しかし、既存ルーターは以下のストリーミング機能を持つ:

- `routers/stt.py:138` — `stream: Annotated[bool, Form()] = False` パラメータ
- `handler_protocol.py:88-90` — `handle_streaming_transcription_request()` メソッド
- `routers/speech.py:62-63` — `stream_format: Literal["audio", "sse"]` パラメータ

`backend=api` 選択時にこれらのストリーミングリクエストをどう処理するか
(明示的に拒否? サイレントに非ストリーミングにフォールバック?) が Section 3.4 / 3.6 で
規定されていない。

**推奨**: `ApiSttHandler` / `ApiTtsHandler` の設計 (Section 3.4) に
ストリーミングリクエスト受信時の振る舞いを明記。

### 3.3 `lang_backend` の `local` フィールドの扱い (軽微)

`TaskBackendConfig` は `backend`, `local`, `api` の 3 フィールドを持つが、
v2 Section 3.2 で `lang_backend` のデフォルトは `backend="api"` であり、
LANG にはローカル推論実装が存在しない (プロセス内 LLM は対象外)。

`lang_backend.backend = "local"` が設定された場合の振る舞いが未規定。
バリデーションで拒否すべきか、将来拡張として許容するか。

**推奨**: Section 3.2 または Section 3.3.3 のバリデーション仕様に
LANG バックエンドの `local` 設定に対する方針を追記。

---

## 4. 重複の有無

v2 設計が提案する新規追加は、既存コードベースと **重複なし**:

| 新規追加 | 既存の類似機構 | 重複? |
|----------|-------------|:-----:|
| `TaskBackendConfig` 型定義 | なし | NO |
| `stt_backend` / `tts_backend` / `lang_backend` | なし | NO |
| `config_overrides.json` 永続化 | なし | NO |
| `ApiSttHandler` / `ApiTtsHandler` | なし | NO |
| `/v1/config` API エンドポイント | なし | NO |
| `clear_caches()` / `rebuild_stt()` / `rebuild_tts()` | なし | NO |

v1 の問題であったデバイス設定の二重化 (`LocalBackendConfig.device` vs `WhisperConfig.inference_device`)
は v2 で `device` フィールドを削除することで解消。

---

## 5. v1 decisions doc との差異 (参考)

v2 は v1 decisions doc (`model-backend-config-decisions.md`) の以下の決定を覆している:

| v1 決定 | v2 での方針 | 理由 |
|---------|-----------|------|
| `Handler` → `Executor` に命名統一 | `Handler` を維持 | API 転送は Executor パターンではない。Protocol 命名に準拠 |
| `Device` → `DeviceType` に命名統一 | `Device` を維持 | upstream と同一 |

これらは意図的な判断変更であり、v2 本文中に理由が明記されている。
decisions doc 側を v2 の方針に合わせて更新することを推奨。

---

## 6. まとめ

| カテゴリ | 件数 | 重要度 |
|---------|:----:|:------:|
| 重複 | 0 | — |
| 矛盾 (要修正) | 1 | **高**: `chat_completion_*` 削除スコープの不足 (Section 3.1) |
| 矛盾 (要検討) | 2 | 低: ストリーミング拒否の規定、LANG `local` の扱い |
| 記述不足 | 1 | 低: ExecutorRegistry テーブルの 2 件漏れ |
| v1 decisions との乖離 | 2 | 情報: 意図的な判断変更、decisions doc の更新を推奨 |
