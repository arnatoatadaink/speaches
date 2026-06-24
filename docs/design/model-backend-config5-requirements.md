# STT/TTS/LANG モデルバックエンド設定 — 修正要件定義 v5

## 前提と方針

本文書は `model-backend-config4-requirements.md` (v4) を、以下の資料に基づいて修正したものである。

- **v4 レビュー** (`model-backend-config4-requirements-review.md`): v4 の各要件と既存実装の精査、`model_fields_set` の pydantic v2 実行時検証
- **v3 レビュー** (`model-backend-config3-requirements-review.md`): v3 の各要件と既存実装の精査、STT ストリーミング互換性分析
- **互換性レビュー** (`model-backend-config-requirements-review.md`): v1 の各要件と既存実装の競合分析
- **v2 レビュー** (`model-backend-config2-requirements-review.md`): v2 の各要件と既存実装の精査、ドキュメント内矛盾の指摘
- **既存実装抽出** (`model-management-architecture.md`): ExecutorRegistry / ModelManager / per-request エンジン選択等の現行設計
- **C++ バックエンドレポート** (`STT_TTS_GPU_Backend_Report.md`): whisper.cpp / sherpa-onnx / kokoro.cpp 等の GPU バックエンド対応状況

### 設計原則

1. **既存の per-request エンジン選択を維持する**: 現在 STT は Whisper + Parakeet、TTS は Piper + Kokoro が model_id に基づいてリクエストごとに選択される。この仕組みは壊さない
2. **既存の WhisperConfig / OrtOptions を維持する**: エンジン固有の設定構造体は廃止せず、バックエンド設定から参照・合成する
3. **C++ エンジンは追加であり置換ではない**: whisper.cpp / kokoro.cpp 等は新しいエンジン種別として既存エンジンと共存する。Vulkan/ROCm 対応はこれらの C++ エンジンが担う
4. **`@lru_cache` は段階的に置換する**: 一括削除ではなく、明示的なキャッシュ無効化レイヤーを導入する
5. **既存プロパティの呼び出しパターンを壊さない**: `executor_registry.vad.model_manager.handle_vad_request()` のような単一 Executor 直接アクセスパターンを維持する
6. **STT ストリーミング互換性を維持する**: 既存の Whisper SSE ストリーミングプロトコル (`stream=True` → `text/event-stream`) を壊さない。STT は常にローカル推論のみとし、API 転送によるレスポンス形式の暗黙的な変化を排除する

---

## 1. 目的

STT / TTS / LANG の各タスクに対して、ローカル推論と外部 API 転送をバックエンドとして選択可能にする。
ただし、STT は既存のストリーミングプロトコル (`stream=True` 時の SSE レスポンス) との互換性を維持するため、ローカル推論のみとする。
ローカル推論では既存の Python エンジン (CTranslate2, ONNX Runtime) に加え、C++ エンジン (whisper.cpp, kokoro.cpp) を選択肢として追加し、GPU バックエンド (CUDA / Vulkan / ROCm) の対応範囲を拡大する。
起動時の環境変数/CLI 引数による初期設定に加え、WebGUI から実行時に設定を変更できるようにする。

---

## 2. 要件一覧

### R1: バックエンドルーティング層

各タスク (TTS / LANG) に対してリクエストのルーティング先を選択可能にする。

- `local` — ローカル推論。**既存の per-request model_id によるエンジン選択を維持する**
- `api` — 外部 API へリクエストを転送

STT は常にローカル推論を使用する (`local` 固定)。

`local` 選択時の挙動:
- STT: Whisper (CTranslate2) + Parakeet (ONNX) + whisper.cpp (将来追加) が共存し、model_id に基づいてリクエストごとにエンジンが選択される (現行通り)
- TTS: Piper (ONNX) + Kokoro (ONNX) + kokoro.cpp (将来追加) が共存し、同様にリクエストごとに選択される
- LANG: ローカル LLM 推論は対象外 (`lang_backend.local` は定義しない)

`api` 選択時の挙動 (TTS / LANG のみ):
- 対象タスクの全リクエストを外部 API に転送する。ローカルエンジンは使用されない

デフォルト:
- STT: `local` (固定、変更不可)
- TTS: `local`
- LANG: `api`

#### STT API 転送の復帰条件

STT を `local` 固定とした判断は、`stream=True` 時の SSE レスポンス形式の互換性を保護するためである。STT API 転送の再導入は、以下のいずれかの条件が満たされた場合に再検討する:

- `stream=True` を使用するクライアントが少数派であることが確認された場合
- API 側がストリーミングレスポンス (SSE) をネイティブにサポートした場合
- 非ストリーミング専用の別エンドポイントを設ける設計が合意された場合

#### v1 からの変更点
> v1 は「1 タスク = 1 バックエンド設定」を想定していたが、既存実装は「1 タスク = 複数エンジン (per-request 選択)」である。
> v2 では `local` / `api` を **ルーティング層** として位置付け、`local` 内部のエンジン選択は既存の `find_executor_for_model_or_raise()` による model_id ベースの振り分けをそのまま維持する。

#### v3 からの変更点
> v3 では STT にも `local` / `api` 選択を提供していたが、`backend=api` かつ `stream=True` 時のクライアント契約が未定義であった (v3 レビュー指摘 #1)。API 転送は非ストリーミングの `TranscriptionResponse` を返すため、既存の SSE ストリーミングプロトコル (`text/event-stream` による `transcript.text.delta` / `transcript.text.done` イベント) を期待するクライアントとの互換性が破壊される。
> v4 では STT を `local` 固定とし、この互換性問題を根本的に排除した。v3 レビューの選択肢 B (互換ラッパーで SSE 形式を維持) も検討したが、ストリーミングセマンティクスの維持 (セグメントごとの delta 配信) は単発結果のラッピングでは実現できないため、API 転送自体を STT のスコープから除外する方針とした。

---

### R2: タスクごとのバックエンド設定フィールド

`Config` に `stt_backend` / `tts_backend` / `lang_backend` フィールドを追加する。

#### 設定構造

```python
class ApiBackendConfig(BaseModel):
    provider: str = "openai"
    base_url: str = ""
    api_key: SecretStr = SecretStr("")
    model_id: str = ""

class SttBackendConfig(BaseModel):
    backend: Literal["local"] = "local"  # STT は local 固定 (ストリーミング互換性維持)
    # local 設定は既存の WhisperConfig / OrtOptions を参照。ここには持たない

class TtsBackendConfig(BaseModel):
    backend: Literal["local", "api"] = "local"
    api: ApiBackendConfig = ApiBackendConfig()
    # local 設定は既存の WhisperConfig / OrtOptions を参照。ここには持たない

class LangBackendConfig(BaseModel):
    backend: Literal["api"] = "api"  # local は対象外
    api: ApiBackendConfig = ApiBackendConfig(
        base_url="http://localhost:11434/v1",
        api_key=SecretStr("cant-be-empty"),
    )
```

`SttBackendConfig` は `backend: Literal["local"]` のみを持ち、将来の拡張のための構造的な予約として存在する。TTS/LANG との構造的一貫性を維持するため定義するが、環境変数 `STT_BACKEND__BACKEND=api` のようなサポート外の値が設定された場合、pydantic のバリデーションエラーが発生する。実装時にエラーメッセージが分かりやすいものになるよう考慮すること。

#### 既存設定との関係

| 設定項目 | 所在 | 変更 |
|----------|------|------|
| `WhisperConfig` (inference_device, device_index, compute_type, cpu_threads, num_workers) | `config.whisper` | **変更なし。既存のまま維持** |
| `OrtOptions` (exclude_providers, provider_priority, provider_opts) | `config.unstable_ort_opts` | **変更なし。既存のまま維持** |
| `stt_backend` / `tts_backend` / `lang_backend` | `config.*_backend` | **新規追加** |

ローカル推論のデバイス・量子化等のエンジン固有設定は既存の `WhisperConfig` / `OrtOptions` がそのまま担う。
`TtsBackendConfig` / `LangBackendConfig` は `local` / `api` のルーティング選択と、`api` 転送先の設定を保持する。

環境変数によるネスト設定:
```
TTS_BACKEND__BACKEND=api
TTS_BACKEND__API__API_KEY=sk-xxx
TTS_BACKEND__API__BASE_URL=https://api.example.com/v1
LANG_BACKEND__API__BASE_URL=https://api.example.com/v1
```

#### v1 からの変更点
> v1 は `LocalBackendConfig(device, model_id)` を定義していたが、これは WhisperConfig の追加パラメータ (device_index, compute_type 等) や OrtOptions のプロバイダー制御を吸収できない。
> v2 では `LocalBackendConfig` を廃止し、ローカル設定は既存の `WhisperConfig` / `OrtOptions` をそのまま使用する (レビュー指摘の選択肢 B: 合成・参照パターン)。

#### v3 からの変更点
> v3 では `SttBackendConfig` に `backend: Literal["local", "api"]` と `api: ApiBackendConfig` を定義していた。v4 では STT ストリーミング互換性のため `backend: Literal["local"]` に変更し、`api` フィールドを除去した。

---

### R3: 既存 chat_completion 設定の統合

既存の `chat_completion_base_url` / `chat_completion_api_key` を `lang_backend.api` に統合する。

#### 移行ルール

1. **移行期間中は両方のフィールドを維持する**
2. 優先順位: `lang_backend.api.*` が **`model_fields_set` で明示的に設定されたと判定される** 場合はそちらを優先。未設定の場合は `chat_completion_*` にフォールバック
3. `chat_completion_*` が設定され `lang_backend.api.*` が未設定の場合、起動時に非推奨警告をログ出力する
4. 環境変数の競合: `CHAT_COMPLETION_BASE_URL` と `LANG_BACKEND__API__BASE_URL` が同時設定された場合、後者を優先し警告を出力する

#### 「明示的に設定」の検出メカニズム

`lang_backend.api` のデフォルト値と `chat_completion_*` のデフォルト値が同一 (`http://localhost:11434/v1`, `cant-be-empty`) であるため、値の比較では明示的な設定を検出できない。

**検出方式**: **親レベル** (`config.lang_backend.model_fields_set`) を使用する。

ネストモデルの検出は、子レベル (`lang_backend.api.model_fields_set`) ではなく親レベル (`config.lang_backend.model_fields_set`) で行う。子レベルはデフォルトコンストラクタの引数が反映されるため、ユーザーが明示的に設定したかどうかを正しく判定できない。

pydantic v2 の `model_fields_set` の実際の挙動:

```python
class LangBackendConfig(BaseModel):
    backend: Literal["api"] = "api"
    api: ApiBackendConfig = ApiBackendConfig(
        base_url="http://localhost:11434/v1",
        api_key=SecretStr("cant-be-empty"),
    )

# Case 1: ユーザーが env vars を設定していない場合
lang = LangBackendConfig()
lang.model_fields_set           # → set()            (親レベル: 空)
lang.api.model_fields_set       # → {'api_key', 'base_url'}  (子レベル: 常に非空!)

# Case 2: ユーザーが LANG_BACKEND__API__BASE_URL を設定した場合
lang2 = LangBackendConfig(api=ApiBackendConfig(base_url="https://custom.com/v1"))
lang2.model_fields_set          # → {'api'}          (親レベル: api が設定された)
lang2.api.model_fields_set      # → {'base_url'}     (子レベル: base_url が設定された)

# Case 3: ユーザーが LANG_BACKEND__BACKEND=api のみ設定した場合
lang3 = LangBackendConfig(backend="api")
lang3.model_fields_set          # → {'backend'}      (親レベル: backend のみ)
lang3.api.model_fields_set      # → {'api_key', 'base_url'}  (子レベル: 常に非空!)
```

**根本原因**: `LangBackendConfig` のデフォルト値 `ApiBackendConfig(base_url=..., api_key=...)` は明示的な引数でコンストラクタを呼び出しているため、この `ApiBackendConfig` インスタンスの `model_fields_set` は常に `{'base_url', 'api_key'}` を含む。ユーザーが環境変数を設定したかどうかに関係なく、`bool(lang_api.model_fields_set)` は **常に `True`** となる。

したがって、`backend` 以外のフィールド (例: `api`) が親レベルの `model_fields_set` に含まれているかどうかで、ユーザーが `lang_backend.api` を意図的に設定したかを判断する:

```python
def resolve_lang_api_config(config: Config) -> ApiBackendConfig:
    lang_api = config.lang_backend.api
    # 親レベル (LangBackendConfig) の model_fields_set を検査する。
    # backend 以外のフィールド (api) が明示的に設定されていれば、
    # ユーザーが lang_backend.api を意図的に設定したと判断する。
    lang_explicitly_set = bool(config.lang_backend.model_fields_set - {"backend"})

    if lang_explicitly_set:
        return lang_api

    if config.chat_completion_base_url != Config.model_fields["chat_completion_base_url"].default:
        logger.warning(
            "chat_completion_base_url is deprecated. Use LANG_BACKEND__API__BASE_URL instead."
        )
        return ApiBackendConfig(
            base_url=config.chat_completion_base_url,
            api_key=config.chat_completion_api_key,
        )

    return lang_api
```

各ケースでの動作:

| ケース | `config.lang_backend.model_fields_set` | `- {"backend"}` | `lang_explicitly_set` | 結果 |
|--------|--------------------------------------|-----------------|----------------------|------|
| env vars なし | `set()` | `set()` | `False` | `chat_completion_*` フォールバック |
| `LANG_BACKEND__API__*` 設定 | `{"api"}` | `{"api"}` | `True` | `lang_backend.api` 使用 |
| `LANG_BACKEND__BACKEND=api` のみ | `{"backend"}` | `set()` | `False` | `chat_completion_*` フォールバック |
| 両方設定 | `{"backend", "api"}` | `{"api"}` | `True` | `lang_backend.api` 優先 |

#### クライアントキャッシュ

`get_completion_client()` の `@lru_cache` は、R4 のキャッシュ無効化レイヤー導入まで維持する。
移行期間中は起動時の値でクライアントを構築し、実行時変更は R4 の仕組みで対応する。

#### LANG の特殊性

`lang_backend` は `backend: Literal["api"]` のみとし、`local` は定義しない。
ローカル LLM 推論が必要な場合はローカル API サーバー (ollama, llama.cpp server 等) を指して `api` 経由で接続する。

#### `SecretStr` のネスト環境変数読み取り

`LANG_BACKEND__API__API_KEY` を `SecretStr` として環境変数から読み取る場合、pydantic_settings のネスト処理で `str` として受け取り内部で `SecretStr` に変換される。この挙動は通常問題ないが、実装時にテストで確認する。

#### v2 からの変更点
> v2 では「明示的に設定されている場合はそちらを優先」としていたが、デフォルト値が同一であるため検出方法が不明確だった。
> v3 では `model_fields_set` による検出メカニズムを明記し、具体的な実装例を示した。

#### v3/v4 からの変更点
> v3 の実装例は `config.lang_backend.model_fields_set - {"backend"}` (親レベル) で検査しており、これは正しかった。しかし補足説明が `lang_backend.api.model_fields_set` (子レベル) と記述されており矛盾していた (v3 レビュー指摘 #2)。
> v4 ではこの矛盾を解消するため子レベル (`lang_api.model_fields_set`) に統一したが、これは誤修正であった。`LangBackendConfig` のデフォルトコンストラクタが `ApiBackendConfig(base_url=..., api_key=...)` を明示的な引数で構築するため、子レベルの `model_fields_set` はユーザーが環境変数を設定していなくても常に truthy となり、`chat_completion_*` フォールバックが到達不能になる (v4 レビュー 2.7)。
> v5 では v3 のコード方式 (親レベル検出) に戻し、補足説明をコードに合わせて修正した。pydantic v2 の実行時検証により、親レベル検出が正しい方式であることが確定した。

---

### R4: 実行時設定変更

起動後にバックエンド設定を変更できるようにする。

#### アーキテクチャ

```
[環境変数 / CLI引数]         [永続化ファイル]
        │                         │
        ▼                         ▼
   BaseConfig (不変)      ConfigOverrides (可変)
        │                         │
        └──────── merge ──────────┘
                    │
                    ▼
             EffectiveConfig (キャッシュ済み参照)
```

1. **BaseConfig**: 起動時に環境変数から構築する `Config` (現行通り)。実行時に変更しない
2. **ConfigOverrides**: 実行時変更のオーバーライド値。永続化ファイル (`config_overrides.json`) に保存
3. **EffectiveConfig**: BaseConfig + ConfigOverrides のマージ結果。**書き込み時に計算してキャッシュし、参照をアトミックに差し替える**。読み取り時は再計算しない

#### ConfigOverrides の型定義

```python
class ConfigOverrides(BaseModel):
    tts_backend: TtsBackendConfig | None = None
    lang_backend: LangBackendConfig | None = None
    # STT は local 固定のため stt_backend は含めない

    def merge_into(self, base: Config) -> Config:
        updates = self.model_dump(exclude_none=True)
        return base.model_copy(update=updates)
```

`ConfigOverrides` は TTS / LANG のバックエンド設定のみを対象とする。STT は `local` 固定のため含めない。`merge_into()` は pydantic の `model_copy(update=...)` を使用し、`None` でないフィールドのみをオーバーライドする。

#### ConfigManager の設計

```python
class ConfigManager:
    def __init__(self, base_config: Config) -> None:
        self._base_config = base_config
        self._overrides = ConfigOverrides()
        self._effective: Config = self._overrides.merge_into(base_config)
        self._executor_registry = ExecutorRegistry(self._effective)
        self._lock = threading.Lock()

    @property
    def base_config(self) -> Config:
        return self._base_config

    @property
    def effective_config(self) -> Config:
        return self._effective  # ロック不要 (参照読み取りはアトミック)

    @property
    def executor_registry(self) -> ExecutorRegistry:
        return self._executor_registry

    def update_overrides(self, overrides: ConfigOverrides) -> None:
        with self._lock:
            self._overrides = overrides
            new_effective = overrides.merge_into(self._base_config)
            self._effective = new_effective  # 参照スワップ (アトミック)
            # 変更されたタスクの Executor のみ再構築
            self._executor_registry.rebuild_tts(new_effective)
```

#### `@lru_cache` の段階的置換

| 関数 | 現状 | 変更 |
|------|------|------|
| `get_config()` | `@lru_cache` | `ConfigManager` シングルトンに置換。BaseConfig は不変、EffectiveConfig を提供 |
| `get_executor_registry()` | `@lru_cache` | `ConfigManager` 経由で取得。R10 の部分再構築を通じて更新 |
| `get_completion_client()` | `@lru_cache` | `ConfigManager` 経由で取得。設定変更時に再構築 |
| `get_speech_client()` | `@lru_cache` | **lru_cache を維持** (下記注記参照) |
| `get_transcription_client()` | `@lru_cache` | **lru_cache を維持** (下記注記参照) |

> **実装注記**: `get_speech_client()` と `get_transcription_client()` はループバック HTTP クライアント (ASGI Transport 経由で自分自身の TTS/STT エンドポイントを呼ぶ) であり、バックエンド設定変更とは直接関係しない。ループバックのリクエストは speech/stt router を経由するため、router 側で effective_config を参照して正しくルーティングされる。したがって `@lru_cache` のまま機能的な問題はない。

`ConfigManager` は内部で各オブジェクトの参照を保持し、設定変更時に対象オブジェクトのみを再構築する。
FastAPI の `Depends()` は `ConfigManager` のメソッドを指すことで、既存の DI パターンとの互換性を維持する。

#### スレッドセーフティ

- `ConfigManager` は `threading.Lock` で設定変更操作を排他制御する
- 読み取り (EffectiveConfig 取得) はロック不要 (キャッシュ済み参照の差し替えはアトミック)
- 書き込み (オーバーライド保存 + マージ計算 + 参照スワップ + 対象オブジェクト再構築) はロック取得が必要

#### `main.py` の `ConfigManager` 初期化とライフサイクル

> **実装注記**: 実装ではモジュールレベルシングルトン (`_config_manager`) + `get_config_manager()` 遅延初期化方式を採用した。`create_app()` は `get_config_manager()` を呼び出して `app.state.config_manager` に設定する。テストでは `mocker.patch("speaches.config_manager._config_manager", test_cm)` でパッチする。

```python
# config_manager.py: モジュールレベルシングルトン
_config_manager: ConfigManager | None = None

def get_config_manager() -> ConfigManager:
    global _config_manager
    if _config_manager is None:
        _config_manager = ConfigManager(Config())
    return _config_manager

# main.py: create_app() で取得して app.state に保持
def create_app() -> FastAPI:
    config_manager = get_config_manager()
    app.state.config_manager = config_manager
    ...
```

`create_app()` 内で `config` が使用される箇所 (ミドルウェア設定、ルーター登録の条件分岐等) は `config_manager.base_config` を参照する。これらは起動時にのみ評価される設定であり、実行時変更の対象外である。

実行時に変更可能な設定 (バックエンド選択、API 接続先等) はリクエストハンドラ内で `config_manager.effective_config` を取得する。

#### `lifespan()` 関数のマイグレーション

既存の `lifespan()` 関数 (`main.py:81-94`) は `get_config()` / `get_executor_registry()` を直接呼び出している。`ConfigManager` 移行後は `app.state.config_manager` 経由でアクセスする:

```python
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    config_manager = app.state.config_manager
    config = config_manager.base_config
    executor_registry = config_manager.executor_registry
    ...
```

#### テスト移行

`dependencies.py:34` のコメントに記載されているように、`get_config()` を直接呼び出すモジュールは `tests/conftest.py` でパッチされている。`ConfigManager` への移行に伴い、以下のテスト関連の変更が必要:

1. **conftest.py のパッチ変更**: `get_config` のパッチを `ConfigManager` のパッチに変更する。`app.dependency_overrides` を活用し、テスト用の `ConfigManager` を注入する
2. **テスト用 ConfigManager の提供**: テストでは `ConfigManager(test_config)` を構築し、`app.state.config_manager` を差し替える
3. **実行時設定変更のテスト**: `ConfigManager.update_overrides()` を呼び出し、`effective_config` が正しく更新されることを検証するテストを追加する

```python
# tests/conftest.py の移行例
@pytest.fixture
def config_manager(test_config: Config) -> ConfigManager:
    return ConfigManager(test_config)

@pytest.fixture
def app(config_manager: ConfigManager) -> FastAPI:
    app = create_app()
    app.state.config_manager = config_manager
    app.dependency_overrides[get_config_manager] = lambda: config_manager
    return app
```

#### v2 からの変更点
> v2 では EffectiveConfig の読み取り方式に矛盾があった (「毎回計算」と「参照差し替え」の混在)。
> v3 では「書き込み時に計算し参照をアトミックに差し替える」方式に統一し、具体的な ConfigManager 実装例を示した。
> また、`main.py` での ConfigManager 初期化タイミングと `create_app()` ライフサイクルの関係、テスト移行方針を明記した。

#### v3 からの変更点
> v3 では `lifespan()` 関数が `get_config()` / `get_executor_registry()` を直接呼び出すマイグレーションが未記載だった (v3 レビュー指摘 #3)。v4 では `app.state.config_manager` 経由でのアクセス方針を追記した。

#### v4 からの変更点
> v4 では `_executor_registry` の `__init__` での初期化が欠落しており、`executor_registry` プロパティが未初期化属性を参照していた (v4 レビュー 2.2)。v5 では `__init__` に `_executor_registry` の初期化を追加し、`update_overrides()` に `rebuild_tts()` 連携を追記した。
> v4 では `ConfigOverrides` の型定義がドキュメント内に存在しなかった (v4 レビュー 2.3)。v5 では `ConfigOverrides` の型定義、対象フィールド、`merge_into()` の実装方針を追記した。
> v4 では `cors_allow_origins` というフィールド名を使用していたが、既存実装は `allow_origins` である (v4 レビュー 2.4)。v5 では `allow_origins` に修正し、`is not None` チェックに合わせた。

---

### R5: 設定変更 REST API

設定の取得・更新を行う REST API エンドポイントを提供する。

- `GET /v1/config` — 現在の EffectiveConfig を取得 (`SecretStr` フィールドはマスクして返す)
- `PUT /v1/config/tts-backend` — TTS バックエンド設定を更新
- `PUT /v1/config/lang-backend` — LANG バックエンド設定を更新

設定変更時の処理:
1. バリデーション (エンジン-デバイス対応チェック等)
2. `ConfigManager` を通じてオーバーライド値を保存
3. `backend=local` ↔ `api` 切替時は対象タスクの Executor ルーティングを更新
4. `backend=api` → `local` 切替時、必要に応じてモデルダウンロードを開始
5. 旧モデルのアンロード (R10 経由)

認証: `Config.api_key` が設定されている場合、設定変更 API にも同じ Bearer 認証を適用する。

#### SecretStr のマスク方式

`GET /v1/config` のレスポンスでは、pydantic v2 の `model_dump()` のデフォルト動作を利用する。`SecretStr` は `model_dump()` 時に `"**********"` を返すため、特別なマスク処理は不要。`model_dump(mode="json")` でシリアライズし、そのまま返す。

#### v3 からの変更点
> v3 では `PUT /v1/config/stt-backend` を提供していたが、STT は `local` 固定となったため v4 で削除した。STT のローカル推論設定 (WhisperConfig / OrtOptions) は既存の環境変数で管理し、実行時変更の対象外とする。

---

### R6: API バックエンド Forwarder

`backend=api` 選択時にリクエストを外部 API に転送する仕組みを追加する。対象は TTS のみ (STT は `local` 固定のため対象外)。

#### 既存 Executor 抽象との関係

既存の `Executor[ManagerT, RegistryT]` は `model_manager` / `model_registry` / `can_handle_model()` を前提としており、API 転送にはこれらが不要である。既存の `Executor` 抽象は変更しない。

API 転送は **ルーティング層** (R1) で実現する:

```
[TTS リクエスト受信]
    │
    ▼
tts_backend == "api" ?
    ├── Yes → ApiTtsForwarder (HTTP 転送)
    │         既存 Executor / find_executor_for_model_or_raise() を経由しない
    └── No  → find_executor_for_model_or_raise() → 既存 Executor (現行通り)
```

STT リクエストは常に既存の Executor パスで処理される (ルーティング分岐なし)。

#### ApiTtsForwarder

`ApiTtsForwarder` は `Executor` を継承しない独立クラスとする。

```python
class ApiTtsForwarder:
    def __init__(self, config: ApiBackendConfig) -> None: ...
    def synthesize(self, text: str, **kwargs) -> AudioResponse: ...
```

- OpenAI API 互換のリクエスト/レスポンス形式をサポートする
- TTS のチャンクストリーミングをパススルーする

#### ルーター側の変更

TTS エンドポイントに API 転送の分岐を追加する。

```python
def speech_endpoint(request, ...):
    config = config_manager.effective_config
    if config.tts_backend.backend == "api":
        return api_tts_forwarder.synthesize(request)
    # 以下、既存のローカル処理 (変更なし)
    executor = find_executor_for_model_or_raise(...)
    ...
```

API 転送時の HTTP クライアント呼び出しは `httpx` の同期クライアントを使用する。

#### Realtime API 経由の TTS 動作

Realtime API の TTS は `get_speech_client()` (`dependencies.py:144-167`) 経由のループバック HTTP で TTS エンドポイントを呼び出す。`tts_backend=api` に切り替えた場合、リクエストフローは以下のようになる:

```
Realtime API → ループバック HTTP → TTS エンドポイント → ApiTtsForwarder → 外部 API
```

ループバッククライアントは `@lru_cache` で構築されるため、R4 の ConfigManager 移行で `@lru_cache` が置換されればキャッシュ問題は解消される。ループバック経由のオーバーヘッド (ASGI transport 経由の内部 HTTP リクエスト) は残るが、直接 `ApiTtsForwarder` を呼ぶ最適化は実測で問題になった場合に将来検討する。

#### v1 からの変更点
> v1 は `ApiSttExecutor` / `ApiTtsExecutor` を既存の `Executor` 基底クラスの派生として定義していたが、`model_manager` / `model_registry` / `can_handle_model()` が不要なため既存抽象に適合しない。
> v2 では API 転送を `Executor` 階層の外に置き、ルーティング層で分岐させる。

#### v3 からの変更点
> v3 では `ApiSttForwarder` と `ApiTtsForwarder` の両方を定義し、STT エンドポイントにもルーティング分岐を追加していた。しかし、`backend=api` かつ `stream=True` 時にレスポンス形式が SSE から JSON に暗黙的に変化する互換性問題が未解決だった (v3 レビュー指摘 #1)。
> v4 では STT を `local` 固定とし、`ApiSttForwarder` を削除した。R6 は TTS の API 転送のみを扱う。STT エンドポイントは既存の同期関数 (`def`) をそのまま維持し、ルーティング分岐を追加しない。

#### v4 からの変更点
> Realtime API 経由の TTS API 転送パス (ループバック HTTP → TTS エンドポイント → ApiTtsForwarder → 外部 API) の動作を注記として追記した (v4 レビュー 2.6)。

---

### R7: モデルダウンロード進捗表示

モデルダウンロード時の進捗をユーザーに通知する。

- CLI: tqdm 進捗バーの表示改善、ダウンロード開始/完了のリッチなログ出力
- WebGUI: SSE でダウンロード進捗をクライアントに通知し、進捗バーを表示

実装方針:
- `download_model_by_id()` にコールバック引数を追加し、進捗情報を通知可能にする
- `huggingface_hub.snapshot_download` の tqdm 出力をインターセプトするラッパーを実装する
- SSE エンドポイント: `GET /v1/downloads/progress` (Server-Sent Events)

---

### R8: WebGUI「Settings」タブ

Gradio UI に設定変更用の「Settings」タブを追加する。

- TTS Backend: local/api 切替、API 設定 (base_url, api_key, model_id)
- LANG Backend: API 設定 (base_url, api_key, model_id)
- STT: ローカル推論設定の表示 (読み取り専用)
- 各セクションに「Apply」ボタン → R5 の設定変更 API を呼び出し
- `backend=local` 時のデバイス設定 (WhisperConfig / OrtOptions) は既存の環境変数設定を表示 (読み取り専用)
- モデルダウンロード時は R7 の SSE 経由で進捗バー表示

#### タブ間状態同期
- Settings タブで TTS バックエンドを `api` に切り替えた場合、TTS タブのモデル一覧を非表示にする
- `local` に戻した場合、モデル一覧を再表示する

#### v3 からの変更点
> v3 では STT Backend の local/api 切替 UI を含んでいたが、STT は `local` 固定となったため v4 で削除した。STT セクションはローカル推論設定の読み取り専用表示のみとする。

---

### R9: デバイス対応マトリクス

#### 方針: 統一型ではなくエンジン別マトリクスを定義する

v1 は全タスク共通の `DeviceType = Literal["auto", "cuda", "rocm", "vulkan", "cpu"]` を定義していたが、
エンジン間でデバイス指定方式が根本的に異なるため (CTranslate2 は文字列、ONNX Runtime はプロバイダーリスト、PyTorch は自動判定)、統一型による抽象化は行わない。

各エンジンの既存設定方式をそのまま維持し、デバイス対応マトリクスをドキュメントとして明確化する。

#### 現行エンジン (Python) のデバイス対応

| エンジン | ランタイム | CUDA | ROCm | Vulkan | CPU | 設定方式 |
|----------|----------|------|------|--------|-----|----------|
| Whisper | CTranslate2 | o | x | x | o | `WHISPER__INFERENCE_DEVICE` |
| Parakeet | ONNX Runtime | o | o (*1) | x (*2) | o | `UNSTABLE_ORT_OPTS__*` |
| Piper | ONNX Runtime | o | o (*1) | x (*2) | o | `UNSTABLE_ORT_OPTS__*` (共有) |
| Kokoro | ONNX Runtime | o | o (*1) | x (*2) | o | `UNSTABLE_ORT_OPTS__*` (共有) |
| VAD (Silero) | ONNX Runtime | o | o (*1) | x (*2) | o | `UNSTABLE_ORT_OPTS__*` (共有) |
| Wespeaker | PyTorch | o | x | x | o | 自動判定 (設定不可) |
| Pyannote | PyTorch | o | x | x | o | 自動判定 (設定不可) |

- (*1) ROCm は MIGraphX ExecutionProvider 経由。`onnxruntime-rocm` パッケージが必要
- (*2) ONNX Runtime には Vulkan EP が存在しない。Windows では DirectML EP で代替可能

#### 追加予定 C++ エンジンのデバイス対応

| エンジン | ランタイム | CUDA | ROCm/HIP | Vulkan | CPU | 備考 |
|----------|----------|------|----------|--------|-----|------|
| whisper.cpp | GGML | o | o | o | o | ビルド時にバックエンド選択。GGML_CUDA / GGML_VULKAN / GGML_HIP |
| kokoro.cpp | GGML | x | x | x | o | TTS.cpp は現時点で Metal (macOS) のみ GPU 対応。CUDA/Vulkan は将来追加予定 |
| sherpa-onnx | ONNX Runtime (C++) | o | o (*3) | x (*4) | o | 実行時に EP 切替可能 |

- (*3) sherpa-onnx の ROCm は MIGraphX EP 経由 (ROCm 7.1+ 推奨)
- (*4) sherpa-onnx (ONNX Runtime) に Vulkan EP は存在しない。Windows では DML EP で代替

#### Vulkan / ROCm 対応の実現パス

現行の Python エンジンでは Vulkan 対応は不可能であり、ROCm 対応も限定的である。
GPU バックエンドの対応範囲を拡大するには C++ エンジンの導入が必要:

| 対応目標 | 実現手段 |
|----------|----------|
| STT + Vulkan | whisper.cpp (`GGML_VULKAN=ON`) の導入 |
| STT + ROCm | whisper.cpp (`GGML_HIP=ON`) の導入、または ONNX Runtime の MIGraphX EP |
| TTS + Vulkan | kokoro.cpp (`GGML_VULKAN=ON`) の導入 |
| TTS + ROCm | ONNX Runtime の MIGraphX EP (Kokoro/Piper)、または kokoro.cpp |

#### v1 からの変更点
> v1 は統一 `DeviceType` 型を定義し、Config レベルでバリデーションする方針だったが、エンジン間のデバイス指定方式の差異 (文字列 vs プロバイダーリスト vs 自動判定) を隠蔽できない。
> v2 では統一型を廃止し、各エンジンの既存設定方式を維持する。Vulkan / ROCm 対応は C++ エンジンの追加で実現する。

---

### R10: ExecutorRegistry の部分再構築

`ExecutorRegistry` をバックエンド設定に基づいて対象タスクの Executor のみ動的に再構築可能にする。

#### 構造変更

現在の `ExecutorRegistry.__init__()` で全 Executor を一括構築するパターンを、タスク単位で Executor 群を管理する構造に変更する。STT / TTS Executor はリストで管理し、vad / speaker_embedding / diarization は既存の単一 Executor 管理を維持する:

```python
class ExecutorRegistry:
    def __init__(self, config: Config) -> None:
        # STT / TTS はリストで管理 (複数エンジン共存)
        self._stt_executors: list[Executor] = self._build_stt_executors(config)
        self._tts_executors: list[Executor] = self._build_tts_executors(config)
        # vad / speaker_embedding / diarization は個別管理を維持
        self._vad_executor: Executor = self._build_vad_executor(config)
        self._wespeaker_speaker_embedding_executor: Executor = self._build_wespeaker_speaker_embedding_executor(config)
        self._pyannote_diarization_executor: Executor = self._build_pyannote_diarization_executor(config)

    def rebuild_stt(self, config: Config) -> None:
        # STT は local 固定のため local/api 切替では呼ばれない。
        # R11 の C++ エンジン追加時にエンジン構成変更で使用する。
        old = self._stt_executors
        self._stt_executors = self._build_stt_executors(config)
        self._graceful_shutdown(old)

    def rebuild_tts(self, config: Config) -> None:
        old = self._tts_executors
        self._tts_executors = self._build_tts_executors(config)
        self._graceful_shutdown(old)
```

#### プロパティの動的化

既存の全プロパティに対応する設計。`translation` は STT の部分集合 (翻訳対応エンジンのみ)、`vad` は単一 Executor を直接返す (既存の呼び出しパターン維持):

```python
TRANSLATION_CAPABLE_ENGINES = {"whisper", "whisper_cpp"}

@property
def transcription(self) -> tuple[Executor, ...]:
    return tuple(self._stt_executors)

@property
def translation(self) -> tuple[Executor, ...]:
    return tuple(e for e in self._stt_executors if e.name in TRANSLATION_CAPABLE_ENGINES)

@property
def text_to_speech(self) -> tuple[Executor, ...]:
    return tuple(self._tts_executors)

@property
def vad(self) -> Executor:
    # 単一 Executor を直接返す (既存互換)
    # executor_registry.vad.model_manager.handle_vad_request() パターンを維持
    return self._vad_executor

@property
def speaker_embedding(self) -> tuple[Executor, ...]:
    return (self._wespeaker_speaker_embedding_executor,)

@property
def diarization(self) -> tuple[Executor, ...]:
    return (self._pyannote_diarization_executor,)

def all_executors(self) -> tuple[Executor, ...]:
    return (
        *self._stt_executors,
        *self._tts_executors,
        self._vad_executor,
        self._wespeaker_speaker_embedding_executor,
        self._pyannote_diarization_executor,
    )
```

#### グレースフルシャットダウン

旧 Executor の差し替え時、`SelfDisposingModel` の `ref_count` を確認する:

1. 新 Executor リストを構築し、参照を差し替える (アトミック)
2. 旧 Executor の ModelManager 内の全 `SelfDisposingModel` について:
   - `ref_count == 0`: 即座に `unload()` を呼ぶ
   - `ref_count > 0`: 処理中のリクエストが完了するまで待機し、完了後に `unload()`
3. 差し替え後の新リクエストは新 Executor で処理される

#### `@lru_cache` との関係

`get_executor_registry()` の `@lru_cache` を `ConfigManager` によるシングルトン管理に置換する。
`ConfigManager` は `ExecutorRegistry` の参照を保持し、設定変更時に `rebuild_stt()` / `rebuild_tts()` を呼び出す。

#### v2 からの変更点
> v2 では `_other_executors: list[Executor]` としてvad / speaker_embedding / diarization を1リストにまとめていたが、以下の問題があった:
> - `translation` は STT の部分集合 (whisper のみ) であり、`_stt_executors` 全体を返すと Parakeet が翻訳リクエストの候補になってしまう
> - `vad` は `executor_registry.vad.model_manager.handle_vad_request()` のように単一 Executor として直接アクセスされており、タプル化すると既存コードが壊れる
> - `_other_executors` にまとめると個別プロパティでの取得ができない
>
> v3 では vad / wespeaker / pyannote を個別フィールドとして管理し、全プロパティの設計を明記した。

#### v3 からの変更点
> v3 の `translation` プロパティは `e.name == "whisper"` でフィルタリングしていたが、R11 で `whisper_cpp` エンジン追加時にフィルタから漏れる問題があった (v3 レビュー指摘 #4)。whisper.cpp は翻訳タスクをサポートしているため、`TRANSLATION_CAPABLE_ENGINES` セットで管理する方式に変更した。`Executor` に `supports_translation: bool` フラグを追加する方式も実装時に検討可能。

#### v4 からの変更点
> v4 ではフィールド名を短縮していた (`_wespeaker_executor`, `_pyannote_executor`) が、既存実装のフィールド名は `_wespeaker_speaker_embedding_executor` / `_pyannote_diarization_executor` である (v4 レビュー 2.5)。v5 では既存実装のフィールド名に合わせた。ビルドメソッド名も同様に `_build_wespeaker_speaker_embedding_executor()` / `_build_pyannote_diarization_executor()` とする。
> v4 では `all_executors()` メソッドの移行方針が未記載だった。v5 では新しい内部リスト構造に基づいた `all_executors()` の実装を追記した。

---

### R11: C++ エンジン統合

whisper.cpp / kokoro.cpp を新しいエンジン種別として追加し、既存の Executor フレームワークに統合する。

#### 統合アーキテクチャ

C++ エンジンは既存の `Executor[ManagerT, RegistryT]` パターンに従い、新しい ModelManager / ModelRegistry 実装として追加する:

```
ExecutorRegistry
├── Executor[whisper]          ← 既存: CTranslate2 (CUDA/CPU)
├── Executor[parakeet]         ← 既存: ONNX Runtime
├── Executor[whisper_cpp]      ← 新規: whisper.cpp (CUDA/Vulkan/ROCm/CPU)
├── Executor[piper]            ← 既存: ONNX Runtime
├── Executor[kokoro]           ← 既存: ONNX Runtime
├── Executor[kokoro_cpp]       ← 新規: kokoro.cpp (CUDA/Vulkan/CPU)
├── Executor[wespeaker]        ← 既存: PyTorch
├── Executor[pyannote]         ← 既存: PyTorch
└── Executor[vad]              ← 既存: ONNX Runtime
```

#### whisper.cpp 統合

- `WhisperCppModelManager`: whisper.cpp のモデルロード/アンロード/推論を管理
- `WhisperCppModelRegistry`: GGUF 形式のモデルファイル管理 (HuggingFace Hub からのダウンロード対応)
- `HfModelFilter`: library_name / tags でのフィルタリングにより、model_id から whisper.cpp vs CTranslate2 Whisper を自動選択
- Python バインディング: サブプロセス呼び出し、または `whispercpp` Python パッケージ経由

#### kokoro.cpp 統合

- `KokoroCppModelManager`: kokoro.cpp のモデルロード/アンロード/推論を管理
- `KokoroCppModelRegistry`: GGUF 形式のモデルファイル管理
- 既存の Kokoro (ONNX) との model_id による自動選択

#### エンジン固有設定

```python
class WhisperCppConfig(BaseModel):
    gpu_backend: Literal["auto", "cuda", "vulkan", "rocm", "cpu"] = "auto"
    device_id: int = 0
    n_threads: int = 4

class KokoroCppConfig(BaseModel):
    # TTS.cpp currently only supports Metal (macOS) GPU acceleration
    gpu_backend: Literal["auto", "metal", "cpu"] = "auto"
    n_threads: int = 4
```

環境変数:
```
WHISPER_CPP__GPU_BACKEND=vulkan
WHISPER_CPP__DEVICE_ID=0
KOKORO_CPP__GPU_BACKEND=cuda
```

#### C++ バイナリの管理

- Docker イメージに各バックエンド (CUDA / Vulkan / ROCm) 向けにビルド済みバイナリを同梱する
- ローカル環境では手動ビルドまたはプリビルドバイナリのダウンロードを案内する
- C++ エンジンが利用不可 (バイナリ未インストール) の場合、対応する Executor を登録しない (グレースフルデグレード)

---

## 3. 決定事項 (v1 未決定事項の解決)

| v1 未決定事項 | v2 での決定 |
|--------------|-------------|
| 設定オーバーライドの永続化先パス | `$XDG_CONFIG_HOME/speaches/config_overrides.json` (デフォルト: `~/.config/speaches/config_overrides.json`) |
| `auto` 検出ロジックのフォールバック順序 | エンジンごとに異なるため統一しない。CTranslate2: 既存の `auto` (CUDA→CPU)。ONNX Runtime: 既存の provider_priority。whisper.cpp: CUDA→Vulkan→ROCm→CPU |
| `rocm` 指定時の `onnxruntime-rocm` 自動検出 | 起動時にパッケージの存在をチェックし、未インストールの場合は警告ログを出力。`exclude_providers` に `ROCMExecutionProvider` を自動追加する |
| `vulkan` 対応の実現可能性 | whisper.cpp / kokoro.cpp の導入により実現可能 (R11)。ONNX Runtime 系は Vulkan 非対応のまま |
| Whisper の ROCm 対応 | whisper.cpp (`GGML_HIP=ON`) で対応。CTranslate2 ベースの Whisper は CUDA/CPU のまま |
| 複数 GPU 環境でのデバイスインデックス指定 | エンジンごとの既存方式を維持: `WHISPER__DEVICE_INDEX`, `UNSTABLE_ORT_OPTS__PROVIDER_OPTS`, `WHISPER_CPP__DEVICE_ID`, `CUDA_VISIBLE_DEVICES` / `HIP_VISIBLE_DEVICES` |
| API バックエンド使用時のストリーミング対応 | TTS: チャンクストリーミングをパススルー。STT: API バックエンド対象外 (`local` 固定) |
| EffectiveConfig の読み取り方式 | 参照差し替え方式。書き込み時にマージ結果を計算し、キャッシュ済み参照をアトミックにスワップする。読み取り時はロック不要 |
| STT エンドポイントの sync/async | `def` (同期) を維持。ルーティング分岐なし (常にローカル推論) |
| 「明示的に設定」の検出メカニズム | **親レベル** (`config.lang_backend.model_fields_set - {"backend"}`) を使用する。子レベル (`lang_backend.api.model_fields_set`) はデフォルトコンストラクタの引数が反映されるため使用不可 (v4 レビューにて pydantic v2 実行時検証で確定) |
| SecretStr のマスク方式 | pydantic v2 の `model_dump()` デフォルト動作 (`"**********"`) を利用 |

## 4. 残存する未決定事項

- whisper.cpp / kokoro.cpp の Python バインディング方式 (サブプロセス vs FFI vs 既存 Python パッケージ)
- GGUF モデルの HuggingFace Hub 上でのモデルカードメタデータ規約 (`library_name`, `tags` の値)
- Docker マルチステージビルドでの C++ バックエンド選択 (全バックエンド同梱 vs ビルド引数で選択)
- sherpa-onnx の統合時期と方式 (R11 のスコープ外とするか、whisper.cpp / kokoro.cpp と同時に統合するか)
- `config_overrides.json` のスキーマバージョニングとマイグレーション方式
- WebGUI Settings タブでの WhisperConfig / OrtOptions の編集対応 (v2 では読み取り専用。将来的に編集可能にするか)

## 5. 実装優先度

| 優先度 | 要件 | 依存 | 理由 |
|--------|------|------|------|
| P1 | R2 (設定フィールド追加) | なし | 他の全要件の基盤 |
| P1 | R1 (ルーティング層) | R2 | R2 と密結合。`*BackendConfig` の `backend` フィールドはルーティング層がなければ使用されない。R2 と同時に実装すべき |
| P1 | R3 (chat_completion 統合) | R2 | LANG バックエンドの即時利用。実装時に `model_fields_set` の検出メカニズムを先に決定する |
| P2 | R4 (実行時設定変更) | R2 | R5, R8, R10 の前提 |
| P2 | R6 (TTS API Forwarder) | R1 | TTS の api バックエンド実装 |
| P3 | R10 (部分再構築) | R4 | 実行時切替の完成 |
| P3 | R5 (REST API) | R4, R10 | 外部からの設定変更 |
| P3 | R9 (デバイスマトリクス) | なし | ドキュメントとバリデーション |
| P4 | R8 (WebGUI Settings) | R5 | UI からの設定変更 |
| P4 | R7 (ダウンロード進捗) | なし | UX 改善 |
| P5 | R11 (C++ エンジン) | R1, R10 | GPU 対応範囲拡大 |

### v3 からの優先度変更
> R6 の説明を「API Forwarder」から「TTS API Forwarder」に変更。STT が対象外となったため、R6 の実装スコープが縮小した。

## 6. v4 からの変更サマリー

| # | 箇所 | v4 レビュー指摘 | v5 での対応 |
|---|------|---------------|------------|
| 1 | R3 | `model_fields_set` の検査対象を `ApiBackendConfig` レベル (`lang_api.model_fields_set`) に変更した結果、デフォルト構築時でも常に truthy となり `chat_completion_*` フォールバックが到達不能になる後方互換性リグレッション (重要度: 高) | v3 の親レベル検出方式 (`config.lang_backend.model_fields_set - {"backend"}`) に戻した。補足説明もコードに合わせて修正。pydantic v2 実行時検証結果に基づく各ケースの動作テーブルを追加 |
| 2 | R1 | STT `local` 固定のトレードオフ文書化不足 (重要度: 低) | STT API 転送の復帰条件 (3 条件) を R1 に追記。`SttBackendConfig` のバリデーションエラーメッセージへの配慮を R2 に追記 |
| 3 | R4 | ConfigManager `_executor_registry` の `__init__` での初期化欠落 (重要度: 中) | `__init__` に `_executor_registry` 初期化を追加。`update_overrides()` に `rebuild_tts()` 連携を追記 |
| 4 | R4 | `ConfigOverrides` 型の未定義 (重要度: 中) | `ConfigOverrides` の型定義、対象フィールド、`merge_into()` メソッドを追記。`_merge()` を `ConfigOverrides.merge_into()` に置換 |
| 5 | R4 | `cors_allow_origins` フィールド名の誤り (重要度: 低) | `allow_origins` に修正し、`is not None` チェックに合わせた |
| 6 | R10 | Executor フィールド名の既存実装との不一致 (重要度: 低) | 既存の `_wespeaker_speaker_embedding_executor` / `_pyannote_diarization_executor` に合わせた。`all_executors()` の移行も追記 |
| 7 | R6 | Realtime API 経由の TTS ループバック動作の注記不足 (重要度: 低) | Realtime API 経由の TTS API 転送パスの動作を注記として追記 |
| 8 | セクション 3 | `model_fields_set` 検出メカニズムの決定事項がネストモデル子レベルと記載 (v4 レビューで確定した内容と不整合) | 親レベル検出方式に修正。v4 レビューの pydantic v2 検証結果で確定済みであることを明記 |
| 9 | セクション 4 | `model_fields_set` の挙動検証が未決定事項に残存 (v4 レビューで検証済み) | v4 レビューで確定済みのため削除 |
