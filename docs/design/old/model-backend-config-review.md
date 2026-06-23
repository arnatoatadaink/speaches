# model-backend-config.md 設計レビュー: 重複と矛盾の分析

日付: 2026-06-20

## 目的

`docs/design/model-backend-config.md` の設計仕様と既存実装を比較し、
**重複** (同じ目的の機構が2つ以上存在) と **矛盾** (設計と実装の不一致) を洗い出す。
このレポートを元に設計ドキュメントの方向性を調整する。

---

## 1. 重複

### 1.1 デバイス設定の二重化 (最重要)

**場所**: `config.py`, `registry.py`

新旧2つのデバイス設定が共存しているが、新しい方は機能していない。

| 設定パス | 用途 | 実際に使用されている |
|----------|------|:---:|
| `config.whisper.inference_device` | Whisper の推論デバイス | YES |
| `config.unstable_ort_opts` | ONNX Runtime プロバイダー制御 (Parakeet/Kokoro/Piper) | YES |
| `config.stt_backend.local.device` | 設計書 3.1/3.2 で定義された新デバイス設定 | **NO** |
| `config.tts_backend.local.device` | 設計書 3.1/3.2 で定義された新デバイス設定 | **NO** |

**実装の状況** (`registry.py`):
- L52: `config.stt_backend.local.device` はログ出力のみ (`logger.debug(f"building local STT executors (device={config.stt_backend.local.device})")`)
- L55: `WhisperModelManager(config.stt_model_ttl, config.whisper)` — 旧設定 `config.whisper` を使用
- L61: `ParakeetModelManager(config.stt_model_ttl, config.unstable_ort_opts)` — 旧設定を使用
- L77-83: TTS も同様に `config.unstable_ort_opts` を使用

**問題**: 
- `PUT /v1/config/stt-backend` で `local.device="cuda"` を設定 → 永続化されるが推論に反映されない
- ユーザーから見ると「設定が効かない」サイレント障害になる

### 1.2 Chat Completion 設定の二重化 (設計で認識済み)

**場所**: `config.py` L145-156

| 設定パス | 用途 |
|----------|------|
| `config.chat_completion_base_url` / `config.chat_completion_api_key` | 旧来の LLM API 設定 |
| `config.lang_backend.api.base_url` / `config.lang_backend.api.api_key` | 新しい統合設定 |

設計書 3.2 で「後方互換のため一時的に両方維持」と記載されており意図的。
`_sync_chat_completion_to_lang_backend` バリデータ (L183-191) でブリッジされている。
実際の API クライアント構築 (`dependencies.py` L138-143) は既に `lang_backend.api` を使用。

**判断が必要**: 旧フィールドをいつ削除するか。

---

## 2. 矛盾

### 2.1 命名の不一致

| 設計書の名前 | 実装での名前 | 場所 |
|-------------|-------------|------|
| `DeviceType` | `Device` | `config.py` L11 |
| `ApiSttExecutor` | `ApiSttHandler` | `executors/api_stt.py` |
| `ApiTtsExecutor` | `ApiTtsHandler` | `executors/api_tts.py` |
| `handle_transcription_request(self, request) -> ...` | `handle_transcription_request(self, request: TranscriptionRequest) -> NonStreamingTranscriptionResponse` | `api_stt.py` L39 |

設計書 Section 3.1 と 3.5 を実装に合わせて更新するか、逆に実装を合わせるか決める必要あり。
現状は `Handler` の方が実態に合っている (Executor パターンではなく単なる API 転送)。

### 2.2 未決定事項 (Section 5) の一部が既に決定済み

設計書 Section 5 の「未決定事項」:

| 未決定事項 | 実装での決定 |
|-----------|-------------|
| `config_overrides.json` のパス | `config.py` L158: `config_overrides_path: Path = Path("config_overrides.json")` — CWD 直下に決定済み |
| APIバックエンド使用時のストリーミング対応レベル | `api_stt.py` L40-41: ストリーミング非対応 (`raise NotImplementedError`), `speech.py` L96-100: SSE 非対応 (`raise HTTPException`) |

残りの未決定事項 (ROCm、複数GPU、Whisper ONNX切替) は未実装のまま。

### 2.3 設計書のフェーズ番号と TODO タスクの対応ずれ

設計書では Phase の順序でリニアに実装することを想定しているが、
実際の実装は Phase をまたいで進んでいる:

| 設計フェーズ | タスク | 状態 |
|-------------|--------|------|
| Phase 1 (Config基盤) | MBC-1,2,3,4 | 全完了 |
| Phase 2 (ExecutorRegistry) | MBC-5,6,7 | 全完了 |
| Phase 3 (APIバックエンド) | MBC-8,9,10 | 全完了 |
| Phase 4 (ダウンロード進捗) | MBC-11,12,13 | 全完了 |
| Phase 5 (設定API/GUI) | MBC-14 | 完了 (エンドポイントのみ) |
| Phase 5 (設定API/GUI) | MBC-15 | **未着手** (モデルアンロード/再ロード) |
| Phase 5 (設定API/GUI) | MBC-16 | **未着手** (Settings タブ) |
| Phase 5 (設定API/GUI) | MBC-17 | **未着手** (バリデーション) |
| Phase 6 (テスト/ドキュメント) | MBC-18,19,20 | **未着手** |

---

## 3. 実装は完了しているが設計書に矛盾なし (参考)

以下は設計通りに実装されている部分:

- **型定義 (Section 3.1)**: `LocalBackendConfig`, `ApiBackendConfig`, `TaskBackendConfig` — 命名以外は一致
- **Config 拡張 (Section 3.2)**: `stt_backend`, `tts_backend`, `lang_backend` フィールド — 一致
- **設定オーバーライド永続化 (Section 3.3.2)**: `load_config_overrides`, `save_config_overrides`, `apply_config_overrides` — 設計通り
- **設定変更 API (Section 3.3.3)**: `GET /v1/config`, `PUT /v1/config/{stt,tts,lang}-backend` — エンドポイント自体は一致
- **API STT/TTS Handler (Section 3.5)**: OpenAI API 互換の転送機能 — 設計通り
- **ダウンロード進捗 (Section 3.4)**: SSE エンドポイント、ProgressTqdm、WebGUI 進捗バー — 設計通り

---

## 4. 判断が必要なポイント

### A. デバイス設定の二重化をどう解消するか

**選択肢**:
1. **新設定に統一**: `stt_backend.local.device` / `tts_backend.local.device` を実際にワイヤリングし、`config.whisper.inference_device` は whisper 固有の他パラメータ用に残す
2. **新設定を削除**: `LocalBackendConfig.device` を削除し、既存の `WhisperConfig.inference_device` / `OrtOptions` で引き続き制御。設計書 3.1 を修正
3. **新設定を維持しつつブリッジ**: `LocalBackendConfig.device` の値を `WhisperConfig.inference_device` / `OrtOptions` に同期するバリデータを追加

### B. Chat Completion 旧フィールドの削除時期

**選択肢**:
1. 次のメジャーバージョンで削除
2. 全 MBC タスクが完了してから削除
3. 上流 (speaches-ai/speaches) の動向に合わせる

### C. MBC-15 (設定変更時のモデル再ロード) の実装方針

現状 `_update_backend()` (`routers/config.py` L44-53) は `get_config.cache_clear()` のみ呼んでおり、
`get_executor_registry` のキャッシュはクリアされない。

インフラは既に揃っている:
- `dependencies.py` L54-59: `clear_caches()` — 全キャッシュをクリアする関数
- `registry.py` L171-181: `rebuild_stt()` / `rebuild_tts()` — モデルアンロード+再構築

**選択肢**:
1. `_update_backend` で `clear_caches()` を呼ぶ (全キャッシュクリア、シンプルだが影響範囲大)
2. `_update_backend` で `get_executor_registry().rebuild_stt/tts()` を呼ぶ (対象限定、既存レジストリを維持)
3. 設計書通り完全に再構築 (レジストリごと破棄して再生成)

### D. 設計書の命名を実装に合わせるか

`DeviceType` → `Device`、`ApiSttExecutor` → `ApiSttHandler` etc.
→ 設計書を実装に合わせて更新するのが自然 (実装の方が実態に即している)

### E. Section 5 (未決定事項) の整理

既に決定済みの項目を Section 5 から除外し、残りの未決定事項の優先度を見直す。
