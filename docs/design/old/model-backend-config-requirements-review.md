# 要件定義 vs 既存実装 — 競合分析レビュー

本文書は `model-backend-config-requirements.md` の各要件 (R1–R10) を既存実装と照合し、
設計・実装時に解決が必要な競合点を整理したものである。

## サマリー

| 要件 | 競合レベル | 概要 |
|------|-----------|------|
| R1 | 高 | 1タスク=1バックエンド設定 vs 1タスク=複数エンジン (per-request選択) |
| R2 | 高 | `LocalBackendConfig(device, model_id)` が WhisperConfig の追加パラメータを吸収できない |
| R3 | 中 | `chat_completion_base_url/api_key` → `lang_backend.api` 移行と lru_cache 依存 |
| R4 | 高 | `@lru_cache` シングルトン群が実行時変更を阻害 |
| R5 | 中 | 設定変更 API のエンドポイント追加自体は新規だが、R4/R10 と連動 |
| R6 | 高 | API Executor が既存 `Executor[ManagerT, RegistryT]` 抽象に適合しない |
| R7 | 低 | 新規機能。既存のダウンロード処理にフック可能 |
| R8 | 低 | 新規 UI タブ。既存タブとの競合なし |
| R9 | 高 | 統一デバイス型がエンジン間のデバイス設定方式の差異を隠蔽できない |
| R10 | 高 | ExecutorRegistry の静的構築パターンと動的再構築要件の矛盾 |

---

## R1: バックエンドタイプ選択 — 1タスク1設定 vs 複数エンジン

### 要件

各タスク (STT/TTS/LANG) に `local` / `api` を1つ選択する。

### 既存実装

- STT は **2つのエンジン** を持つ: Whisper (CTranslate2) + Parakeet (ONNX Runtime)
  - `registry.py:81-83` — `transcription` プロパティが `(whisper_executor, parakeet_executor)` のタプルを返す
- TTS も **2つのエンジン** を持つ: Piper (ONNX) + Kokoro (ONNX)
  - `registry.py:90-91` — `text_to_speech` プロパティが `(piper_executor, kokoro_executor)` のタプルを返す
- エンジンの選択は **リクエスト時に model_id から自動決定** される
  - `routers/utils.py:39-48` — `find_executor_for_model_or_raise()` が model_id の HuggingFace メタデータで対応エンジンをマッチング

### 競合

要件は「STT は local か api か」という二者択一を想定しているが、既存実装は **リクエストごとに model_id に基づいてエンジンが選択される** 設計。以下の未定義ケースが生じる:

1. `stt_backend=local` のとき、Whisper と Parakeet の両方が有効か？ 片方だけか？
2. `stt_backend.local.model_id` を設定した場合、per-request の model_id 選択をオーバーライドするのか？
3. `stt_backend=api` のとき、全 STT リクエストを外部転送するのか、特定モデルだけか？

### 影響範囲

- `executors/shared/registry.py` — ExecutorRegistry のプロパティ構造
- `routers/stt.py`, `routers/speech.py` — エンジン選択ロジック
- `routers/utils.py:39-48` — `find_executor_for_model_or_raise()`

---

## R2: タスクごとのバックエンド設定フィールド — LocalBackendConfig の粒度不足

### 要件

```python
class LocalBackendConfig(BaseModel):
    device: DeviceType = "auto"
    model_id: str | None = None
```

### 既存実装

WhisperConfig (`config.py:14-21`) は `device` と `model_id` 以外にも複数の設定を持つ:

```python
class WhisperConfig(BaseModel):
    inference_device: Device = "auto"
    device_index: int | list[int] = 0       # マルチGPU対応
    compute_type: Quantization = "default"  # 量子化設定
    cpu_threads: int = 0                    # CPU最適化
    num_workers: int = 1                    # ワーカー数
```

OrtOptions (`config.py:24-37`) も ONNX Runtime 固有の設定を保持:

```python
class OrtOptions(BaseModel):
    exclude_providers: list[str] = [...]     # プロバイダー除外リスト
    provider_priority: dict[str, int] = ...  # 優先度順序
    provider_opts: dict[str, dict] = {}      # プロバイダー固有オプション
```

### 競合

`LocalBackendConfig(device, model_id)` は WhisperConfig の `device_index` / `compute_type` / `cpu_threads` / `num_workers` や OrtOptions の provider 制御を包含しない。設計上の選択肢:

- **A**: `LocalBackendConfig` にエンジン固有フィールドを追加 → 汎用性が失われる
- **B**: `LocalBackendConfig` を薄いラッパーとし、既存の `WhisperConfig` / `OrtOptions` を参照 → 設定構造が二重化
- **C**: 既存の `WhisperConfig` / `OrtOptions` を廃止して `LocalBackendConfig` に統合 → 後方互換が壊れる

### 影響範囲

- `config.py:14-37` — `WhisperConfig`, `OrtOptions`
- `executors/whisper.py` — `WhisperModelManager.__init__()` が `WhisperConfig` を直接受け取る
- `executors/parakeet.py`, `executors/piper.py`, `executors/kokoro.py` — `OrtOptions` を受け取る

---

## R3: 既存 chat_completion 設定の統合

### 要件

`chat_completion_base_url` / `chat_completion_api_key` を `lang_backend.api` に統合。移行期間中は両方維持。

### 既存実装

- `config.py:121-122`:
  ```python
  chat_completion_base_url: str = "http://localhost:11434/v1"
  chat_completion_api_key: SecretStr = SecretStr("cant-be-empty")
  ```
- `dependencies.py:127-134` — `get_completion_client()` が `@lru_cache` で上記フィールドから `AsyncOpenAI` クライアントを構築
- `routers/chat.py:229-354` — `CompletionClientDependency` 経由でクライアントを利用

### 競合

1. **二重設定の優先順位**: `lang_backend.api.base_url` と `chat_completion_base_url` が両方設定された場合の解決ルール
2. **環境変数の競合**: `CHAT_COMPLETION_BASE_URL` (既存) vs `LANG_BACKEND__API__BASE_URL` (新規) が同時設定された場合
3. **クライアントキャッシュ**: `get_completion_client()` の `@lru_cache` は `lang_backend.api` の実行時変更を反映できない
4. **LANG の特殊性**: LANG はローカルLLM推論が対象外 (ローカルAPI経由で対応) のため、`lang_backend.local` は実質デッドコード

### 影響範囲

- `config.py:121-122` — 旧フィールド
- `dependencies.py:127-134` — クライアント生成
- `routers/chat.py` — 全体

---

## R4: 実行時設定変更 — `@lru_cache` シングルトンの壁

### 要件

起動後にバックエンド設定を変更可能にする。オーバーライド値を永続化ファイルに保存し、環境変数ベースとマージ。

### 既存実装

以下の関数が全て `@lru_cache` でシングルトン化されている (`dependencies.py`):

| 関数 | 行 | 返り値 |
|------|-----|--------|
| `get_config()` | 35-37 | `Config` |
| `get_executor_registry()` | 47-50 | `ExecutorRegistry` |
| `get_completion_client()` | 127-134 | `AsyncCompletions` |
| `get_speech_client()` | 145-167 | `AsyncSpeech` |
| `get_transcription_client()` | 178-200 | `AsyncTranscriptions` |

さらに `main.py:98` で `config = get_config()` が app 構築前に呼ばれ、その値が `lifespan` やルーター登録に使用される。

### 競合

1. **キャッシュ無効化の連鎖**: Config 変更 → ExecutorRegistry 再構築 → 各クライアント再構築の依存チェーンをアトミックに処理する必要がある
2. **スレッドセーフティ**: `lru_cache` の `cache_clear()` は並行リクエスト処理中に呼ぶと不整合が生じうる
3. **eagerly loaded な依存**: `main.py:98` の `get_config()` 呼び出しは app オブジェクト構築時に実行される。Uvicorn の reload 以外でこの値を変更する手段がない
4. **永続化レイヤー**: 現在の `Config(BaseSettings)` は `pydantic_settings` の環境変数読み取りのみ。`config_overrides.json` とのマージロジックは新規実装が必要
5. **テストへの影響**: `tests/conftest.py` が `get_config` をパッチしている旨のコメントあり (`dependencies.py:34`)。実行時変更対応でパッチ方式が変わる可能性

### 影響範囲

- `dependencies.py` — 全キャッシュ関数
- `main.py:98` — eager config load
- `tests/conftest.py` — テストパッチ

---

## R5: 設定変更 REST API

### 要件

`GET /v1/config`, `PUT /v1/config/stt-backend` 等のエンドポイントを追加。

### 競合

エンドポイント自体は新規追加のため直接の競合はないが、以下に依存:

1. **R4 の解決が前提**: 設定を変更しても反映される仕組みがないと API は無意味
2. **R10 の解決が前提**: Executor 再構築ができないと `backend` 切替は完了しない
3. **認証**: `main.py:161-163` で `api_key` が設定されている場合は `http_dependencies` にルーターが追加される。設定変更 API にも同じ認証が必要
4. **Config のシリアライズ**: `SecretStr` フィールド (`chat_completion_api_key`, `api_key`) の GET レスポンスでの扱い

---

## R6: API バックエンド Executor — 既存 Executor 抽象との不適合

### 要件

`ApiSttExecutor`, `ApiTtsExecutor` を追加。外部 API にリクエストを転送する。

### 既存実装

`Executor` クラス (`executors/shared/executor.py:8-17`):

```python
class Executor[ManagerT, RegistryT: ModelRegistry](BaseModel):
    name: str
    model_manager: ManagerT       # ローカルモデルのライフサイクル管理
    model_registry: RegistryT     # HuggingFace モデルレジストリ
    task: ModelTask

    def can_handle_model(self, model_id: str, model_card_data: ModelCardData) -> bool:
        return self.model_registry.hf_model_filter.passes_filter(model_id, model_card_data)
```

### 競合

API バックエンドは以下の点で既存 `Executor` 抽象の前提を壊す:

1. **`model_manager` が不要**: API 転送にローカルモデルのロード/アンロード管理は不要
2. **`model_registry` が不要**: HuggingFace メタデータによるモデルフィルタリングは外部 API では意味がない
3. **`can_handle_model()` が機能しない**: 外部 API のモデル ID は HuggingFace 形式とは限らない
4. **リクエスト処理パターンの違い**: ローカル Executor はモデルをロードして推論を実行するが、API Executor は HTTP リクエストを転送する

`find_executor_for_model_or_raise()` (`routers/utils.py:39-48`) は `Executor.can_handle_model()` に依存しており、API Executor をこのフローに乗せるには抽象の再設計が必要。

### 影響範囲

- `executors/shared/executor.py` — `Executor` 基底クラス
- `executors/shared/registry.py` — ExecutorRegistry のプロパティ
- `routers/utils.py:39-48` — executor 選択ロジック
- `routers/stt.py`, `routers/speech.py` — executor 呼び出し

---

## R7: モデルダウンロード進捗表示

### 要件

CLI での tqdm 改善、WebGUI で SSE/WebSocket による進捗通知。

### 既存実装

- `main.py:89-92` — `download_model_by_id()` はログ出力のみ (`Downloading model: {model_id}` → `Successfully downloaded`)
- `registry.py:116-120` — `download_model_by_id()` は `model_registry.download_model_files_if_not_exist()` を呼ぶだけ

### 競合

直接的な競合は少ないが:

1. `download_model_by_id()` は同期関数。SSE/WebSocket 通知にはダウンロード進捗のコールバック機構が必要
2. `huggingface_hub.snapshot_download` の tqdm 進捗をインターセプトするラッパーが必要

---

## R8: WebGUI「Settings」タブ

### 要件

Gradio UI に設定変更タブを追加。

### 既存実装

- `ui/app.py` — 既存の `create_gradio_demo()` は STT / TTS / Audio Chat タブを提供
- 各タブ (`ui/tabs/stt.py`, `ui/tabs/tts.py`) は `/v1/models` からモデル一覧を取得

### 競合

直接的な競合はない (新規タブ追加)。ただし:

1. 既存タブがバックエンド設定を考慮していない: STT/TTS タブのモデル一覧は `backend=api` 時に無意味になる
2. Settings タブの変更が他タブの表示に影響する場合、タブ間の状態同期が必要

---

## R9: デバイス統一型 — エンジン間のデバイス設定方式の分裂

### 要件

```python
DeviceType = Literal["auto", "cuda", "rocm", "vulkan", "cpu"]
```

### 既存実装

デバイスの表現方法がエンジンによって完全に異なる:

**CTranslate2 (Whisper)**:
- `config.py:6` — `Device = Literal["cpu", "cuda", "auto"]` (rocm/vulkan なし)
- CTranslate2 は ROCm/Vulkan を **サポートしていない**
- `WhisperConfig.inference_device` として直接文字列を渡す

**ONNX Runtime (Parakeet/Kokoro/Piper)**:
- `config.py:24-37` — `OrtOptions` で ExecutionProvider リストを制御
- デバイスは「プロバイダー名」で間接的に指定: `CUDAExecutionProvider`, `ROCMExecutionProvider` 等
- 優先度ベースのソートで選択 (`provider_priority`)

### 競合

1. **表現の不一致**: `DeviceType = "rocm"` という統一型を定義しても、CTranslate2 に渡す際は無効値。変換レイヤーが必要
2. **粒度の不一致**: OrtOptions は provider_priority / provider_opts / exclude_providers で細かく制御可能。`DeviceType` 一つに集約すると情報が失われる
3. **エンジン制約のバリデーション**: R9 の対応マトリクスのバリデーションを Config レベルで行う場合、Config がエンジン種別を知る必要がある。しかし現在のエンジン選択は per-request (R1 の競合と連動)
4. **`auto` の意味の違い**: CTranslate2 の `auto` は faster-whisper 内部の CUDA/CPU 判定。R9 の `auto` は CUDA → ROCm → Vulkan → CPU のフォールバック。挙動が異なる

### 影響範囲

- `config.py:6` — `Device` 型
- `config.py:14-21` — `WhisperConfig`
- `config.py:24-37` — `OrtOptions`
- `executors/shared/base_model_manager.py:19-34` — `get_ort_providers_with_options()`
- `executors/whisper.py` — CTranslate2 モデルロード

---

## R10: ExecutorRegistry の動的再構築

### 要件

設定変更時にキャッシュをクリアし、対象タスクの Executor のみ再構築。他タスクに影響なし。

### 既存実装

`ExecutorRegistry.__init__()` (`registry.py:33-79`) で全 Executor を一括構築:

```python
class ExecutorRegistry:
    def __init__(self, config: Config) -> None:
        self._whisper_executor = Executor[...](...)     # STT
        self._parakeet_executor = Executor[...](...)    # STT
        self._piper_executor = Executor[...](...)       # TTS
        self._kokoro_executor = Executor[...](...)      # TTS
        self._wespeaker_... = Executor[...](...)        # Speaker
        self._pyannote_... = Executor[...](...)         # Diarization
        self._vad_executor = Executor[...](...)         # VAD
```

`get_executor_registry()` (`dependencies.py:47-50`) は `@lru_cache` でシングルトン化。

### 競合

1. **部分再構築の困難**: 全 Executor がコンストラクタで一括生成される。STT だけ再構築するには、個別の Executor を差し替え可能な構造に変更が必要
2. **プロパティの静的マッピング**: `transcription` / `text_to_speech` 等のプロパティがハードコードされたタプルを返す。動的にエンジンリストを組み替える仕組みがない
3. **モデルアンロードの安全性**: Executor を差し替える際、旧 Executor の `SelfDisposingModel` が処理中の場合がある。`SelfDisposingModel` は `ref_count` ベースのライフサイクル管理 (`base_model_manager.py:50-51`) を持つが、Executor 単位でのグレースフルシャットダウンは未実装
4. **lru_cache との連携**: `get_executor_registry.cache_clear()` を呼ぶと全 Executor が新規構築される。「対象タスクのみ」の再構築には別のキャッシュ戦略が必要

---

## 設計書 (`model-backend-config.md`) と要件定義の乖離

既存の設計書自体も要件定義と以下の点で乖離している:

| 項目 | 設計書 | 要件定義 |
|------|--------|---------|
| DeviceType | `Literal["cpu", "cuda", "auto"]` | `auto / cuda / rocm / vulkan / cpu` |
| R1 の多エンジン問題 | 言及なし | 言及なし (両方とも未解決) |
| R6 の Executor 抽象 | `ApiSttExecutor` / `ApiTtsExecutor` を独立クラスとして定義 | 同様だが `Executor` 基底との関係は未定義 |

設計書を要件定義に合わせて更新する際は、本レビューの競合点を先に解決する必要がある。
