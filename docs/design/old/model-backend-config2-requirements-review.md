# v2 要件定義レビュー — 既存実装との互換性分析

本文書は `model-backend-config2-requirements.md` (v2) を既存実装と照合し、
v1 レビューで指摘された競合の解決状況と、v2 で新たに生じた課題を整理したものである。

対象コミット: 993994f (master)

---

## 1. v1 競合の解決状況サマリー

| 要件 | v1 競合レベル | v2 での解決状況 | 残存リスク |
|------|-------------|---------------|-----------|
| R1 (バックエンドタイプ) | 高 | **解決** — `local`/`api` をルーティング層に再定義。per-request 選択を維持 | なし |
| R2 (設定フィールド) | 高 | **解決** — `LocalBackendConfig` を廃止。既存 WhisperConfig/OrtOptions を維持 | なし |
| R3 (chat_completion 統合) | 中 | **概ね解決** — 移行ルールと優先順位を定義 | 「明示的に設定」の検出方法が未定義 (後述) |
| R4 (実行時設定変更) | 高 | **概ね解決** — ConfigManager シングルトン提案 | 内部矛盾あり (後述)、テスト影響未記載 |
| R6 (API Executor) | 高 | **解決** — Executor 階層外に ApiForwarder を配置。ルーティング層で分岐 | sync/async の不整合 (後述) |
| R9 (デバイス統一型) | 高 | **解決** — 統一 DeviceType を廃止。エンジン別設定方式を維持 | なし |
| R10 (動的再構築) | 高 | **概ね解決** — タスク単位の rebuild メソッドを定義 | プロパティ設計の穴あり (後述) |

**総評**: v1 レビューで「高」と判定された 5 件 (R1, R2, R6, R9, R10) のうち 4 件は根本的な設計方針の転換により解決されている。v2 の最大の改善点は「既存の仕組みを壊さない」原則を明確に打ち出し、新機能を既存アーキテクチャの外側に追加する方針を採った点にある。

---

## 2. v2 で新たに検出された課題

### 2.1 R6 STT ストリーミング — ドキュメント内矛盾

**箇所**: R6 の ApiForwarder 説明 (L238) vs 決定事項テーブル (L474)

| 箇所 | 記述 |
|------|------|
| R6 (L238) | 「ストリーミング対応: TTS のチャンク転送、**STT のストリーミング応答**をパススルーする」 |
| 決定事項 (L474) | 「STT: **非ストリーミング (完了まで待機して返す)**」 |

同一文書内で STT ストリーミングの API 転送について対立する記述が存在する。

**推奨**: 決定事項の「非ストリーミング」を正とし、R6 の記述を修正する。
理由: OpenAI Whisper API はストリーミング応答をサポートしておらず、外部 API 転送のユースケースでは非ストリーミングが妥当。

---

### 2.2 R4 EffectiveConfig の読み取り方式 — 内部矛盾

**箇所**: R4 のアーキテクチャ説明 (L155) vs スレッドセーフティ説明 (L173)

| 箇所 | 記述 | 意味する設計 |
|------|------|-------------|
| L155 | 「EffectiveConfig: BaseConfig + ConfigOverrides のマージ結果。**読み取り時に毎回計算する**」 | 毎回マージ計算 |
| L173 | 「読み取り (EffectiveConfig 取得) はロック不要 (**参照の差し替えはアトミック**)」 | キャッシュされた参照をスワップ |

「毎回計算」と「参照差し替え」は異なる設計である:

- **毎回計算**: 読み取り時にロックが必要 (BaseConfig + ConfigOverrides を一貫した状態で読む必要がある)
- **参照差し替え**: 書き込み時に新しい EffectiveConfig を計算し、参照をアトミックにスワップ。読み取り時はロック不要

**推奨**: 「参照差し替え」方式を正とし、L155 を修正する。
設計を具体化すると:

```python
class ConfigManager:
    def __init__(self, base_config: Config) -> None:
        self._base_config = base_config
        self._overrides = ConfigOverrides()
        self._effective: Config = self._merge(base_config, self._overrides)
        self._lock = threading.Lock()

    @property
    def effective_config(self) -> Config:
        return self._effective  # ロック不要 (参照読み取りはアトミック)

    def update_overrides(self, overrides: ConfigOverrides) -> None:
        with self._lock:
            self._overrides = overrides
            new_effective = self._merge(self._base_config, overrides)
            self._effective = new_effective  # 参照スワップ (アトミック)
```

---

### 2.3 R10 プロパティ設計の穴 — translation / vad 等の未対応

**箇所**: R10 のプロパティ動的化 (L386-397)

v2 は `transcription` / `text_to_speech` のみを例示しているが、既存の ExecutorRegistry には以下のプロパティも存在する:

```python
# registry.py の既存プロパティ
@property
def translation(self):      # (whisper,) — STT の部分集合
    return (self._whisper_executor,)

@property
def vad(self):               # 単一 Executor を直接返す (タプルではない)
    return self._vad_executor

@property
def speaker_embedding(self): # (wespeaker,)
    return (self._wespeaker_speaker_embedding_executor,)

@property
def diarization(self):       # (pyannote,)
    return (self._pyannote_diarization_executor,)
```

v2 の `_stt_executors: list[Executor]` をフラットリストにすると、以下の問題が生じる:

1. **`translation` は STT の部分集合**: `translation` プロパティは whisper のみを返す (parakeet は翻訳非対応)。`_stt_executors` 全体を返すと parakeet が翻訳リクエストに対しても候補になってしまう
2. **`vad` は単一 Executor を直接返す**: `executor_registry.vad.model_manager.handle_vad_request()` のように直接アクセスされている (`routers/stt.py:75`, `routers/stt.py:155`)。タプル化するとこのパターンが壊れる
3. **`_other_executors` の粒度**: vad, wespeaker, pyannote を1リストにまとめると、個別プロパティでの取得ができなくなる

**推奨**: R10 のプロパティ設計を明確化する。以下のような構造を推奨:

```python
class ExecutorRegistry:
    def __init__(self, config: Config) -> None:
        self._stt_executors: list[Executor] = ...
        self._tts_executors: list[Executor] = ...
        # vad / speaker_embedding / diarization は個別管理を維持
        self._vad_executor: Executor = ...
        self._wespeaker_executor: Executor = ...
        self._pyannote_executor: Executor = ...

    @property
    def transcription(self) -> tuple[Executor, ...]:
        return tuple(self._stt_executors)

    @property
    def translation(self) -> tuple[Executor, ...]:
        # STT executors のうち翻訳対応のもののみを返す
        return tuple(e for e in self._stt_executors if e.name == "whisper")

    @property
    def vad(self) -> Executor:
        return self._vad_executor  # 単一 Executor を直接返す (既存互換)
```

---

### 2.4 R3 移行ルールの「明示的に設定」検出問題

**箇所**: R3 移行ルール 2 (L119)

> 「`lang_backend.api.*` が明示的に設定されている場合はそちらを優先。未設定の場合は `chat_completion_*` にフォールバック」

`LangBackendConfig.api` のデフォルト値:

```python
# v2 要件 (L81)
class LangBackendConfig(BaseModel):
    api: ApiBackendConfig = ApiBackendConfig(
        base_url="http://localhost:11434/v1",
        api_key=SecretStr("cant-be-empty"),
    )
```

既存 Config のデフォルト値:

```python
# config.py:121-122
chat_completion_base_url: str = "http://localhost:11434/v1"
chat_completion_api_key: SecretStr = SecretStr("cant-be-empty")
```

両者のデフォルト値が **同一** であるため、ユーザーが `LANG_BACKEND__API__BASE_URL` を明示的に設定したのか、デフォルト値のままなのかを区別できない。

**推奨**: 以下のいずれかの検出メカニズムを明記する:

- **A**: `pydantic.BaseModel.model_fields_set` を使用して、明示的に設定されたフィールドを判定する
- **B**: `LangBackendConfig.api.base_url` のデフォルト値をセンチネル (空文字列 `""`) にし、空の場合に `chat_completion_base_url` にフォールバックする

選択肢 A が pydantic の標準機能を活用でき、デフォルト値の意味を変更しないため推奨。ただし `BaseSettings` の環境変数読み取り時に `model_fields_set` が正しく設定されるかの検証が必要。

---

### 2.5 R6 sync エンドポイント vs async ApiForwarder の不整合

**箇所**: R6 のルーター側変更例 (L245-252)

v2 の例:
```python
async def transcription_endpoint(request, ...):
    if config.stt_backend.backend == "api":
        return await api_stt_forwarder.transcribe(request)
```

既存の実装 (`routers/stt.py:124`):
```python
def transcribe_file(  # 同期関数
    executor_registry: ExecutorRegistryDependency,
    ...
) -> Response | StreamingResponse:
```

現行の STT エンドポイントは **同期関数 (`def`)** であり、内部で `asyncio.run()` を呼ぶパターンすら存在する (`stt.py:143`)。v2 の例示は `async def` になっているが、実際には:

1. API 転送は HTTP クライアント呼び出しなので `async` が自然
2. ローカル推論は CPU バウンドの同期処理なので `def` が自然 (FastAPI がスレッドプールで実行)
3. 1つのエンドポイント内で `if/else` 分岐すると、`async def` + ローカル推論の場合にイベントループをブロックするリスクがある

**推奨**: 2つの選択肢を検討し、方針を明記する:

- **A**: エンドポイントは `def` のまま維持し、API 転送時は `asyncio.run()` でラップする (既存パターンと一貫性あり)
- **B**: API 転送ブランチを別の `async` エンドポイントとして分離し、ルーティング層でディスパッチする

選択肢 B が設計として clean だが実装コストが高い。選択肢 A は既存パターンとの一貫性が高い。

---

### 2.6 R4 テスト影響の未記載

**箇所**: R4 の `@lru_cache` 段階的置換 (L158-168)

`dependencies.py:34` のコメント:
```python
# WARN: Any new module that ends up calling this function directly (not through `FastAPI`
# dependency injection) should be patched in `tests/conftest.py`
```

v1 レビュー (R4) でこの問題を指摘していたが、v2 では言及がない。

`get_config()` を `ConfigManager` シングルトンに置換する場合、以下のテスト関連の変更が必要:

1. `tests/conftest.py` の `get_config` パッチを `ConfigManager` のパッチに変更
2. `ConfigManager` をテストで差し替え可能にする DI の仕組み (FastAPI `app.dependency_overrides` の活用)
3. 実行時設定変更のテスト自体の設計

**推奨**: R4 に「テスト移行」セクションを追加し、conftest.py の変更方針を記載する。

---

## 3. 要件ごとの詳細レビュー

### R1: バックエンドルーティング層 — 適切に解決

v2 は `local`/`api` をルーティング層として再定義し、`local` 内部の per-request エンジン選択を既存の `find_executor_for_model_or_raise()` にそのまま委譲する方針を採った。これは v1 の最大の競合 (1 タスク = 1 設定 vs 1 タスク = 複数エンジン) を適切に解決している。

**検証結果**: 既存の `routers/stt.py:150-151` のフローに `backend == "api"` 判定を先頭に追加するだけで、既存コードパスへの影響は最小限に抑えられる。

---

### R2: 設定フィールド — 適切に解決

`LocalBackendConfig` の廃止と「合成・参照パターン」(選択肢 B) の採用は正しい判断。既存の `WhisperConfig` / `OrtOptions` の構造とフィールド名がそのまま維持されるため、移行リスクが低い。

**検証結果**: `config.py` の `WhisperConfig` (L14-21) と `OrtOptions` (L24-37) が変更なしで維持されることを確認。`*BackendConfig` は純粋な追加フィールドであり、既存フィールドとの名前衝突もない。

環境変数のネスト (`STT_BACKEND__BACKEND=local`) は `Config.model_config = SettingsConfigDict(env_nested_delimiter="__")` (L49) により自動的にサポートされる。

---

### R3: chat_completion 統合 — 概ね解決、検出方法要明確化

移行ルール自体は妥当だが、2.4 で指摘した「明示的に設定」の検出問題が残存する。それ以外の設計 (優先順位、非推奨警告、環境変数競合時の挙動) は適切に定義されている。

**追加確認事項**: `LANG_BACKEND__API__API_KEY` を `SecretStr` として環境変数から読み取る場合、pydantic_settings のネスト処理が正しく動作するかの検証が必要。`SecretStr` のネスト入力は `str` として受け取り内部で変換されるため、通常は問題ないが、テストで確認すべき。

---

### R4: 実行時設定変更 — 方向性は正しいが詳細に課題

ConfigManager シングルトンへの移行方針は妥当。`@lru_cache` の段階的置換という慎重なアプローチも好ましい。

ただし以下の未解決点がある:

1. **EffectiveConfig 読み取り方式の矛盾** (2.2 参照)
2. **テスト影響の未記載** (2.6 参照)
3. **`main.py:98` の `get_config()` 置換**: v2 は「`ConfigManager.base_config` の参照に置き換える」としているが、`create_app()` 内で `config` が使用される箇所 (L99, L102, L105, L121, L148, L162, L182, L191, L196, L199) が多い。`ConfigManager` の初期化タイミングと `create_app()` のライフサイクルの関係を明確にする必要がある

---

### R5: 設定変更 REST API — 問題なし

エンドポイント設計は標準的で既存ルーターとの競合はない。認証に `Config.api_key` を使用する点も `main.py:162-163` の既存パターンと一致する。

**補足**: `GET /v1/config` で `SecretStr` をマスクする方針は明記されているが、マスク方式 (例: `"***"`, `null`, フィールド省略) を明確にすべき。pydantic v2 の `SecretStr` は `model_dump()` 時に `"**********"` を返すため、特別な処理なしで安全にシリアライズできる。

---

### R6: API バックエンド Executor — 方針は正しいが実装詳細に課題

Executor 階層外に ApiForwarder を配置する設計は v1 の最大の競合を適切に解決している。`Executor.can_handle_model()` や `model_manager` / `model_registry` への不要な依存を避けつつ、既存の Executor フレームワークを無変更で維持できる。

残存課題:
- STT ストリーミングの矛盾 (2.1 参照)
- sync/async の不整合 (2.5 参照)

---

### R7: モデルダウンロード進捗表示 — 問題なし

新規機能であり、既存実装との競合は少ない。`download_model_by_id()` へのコールバック追加は後方互換を維持しつつ拡張可能。

---

### R8: WebGUI Settings タブ — 問題なし

新規タブ追加であり、既存タブとの直接的な競合はない。タブ間状態同期 (L286-288) への言及も適切。

---

### R9: デバイス対応マトリクス — 適切に解決

統一 DeviceType の廃止は正しい判断。エンジン間のデバイス指定方式の根本的な差異 (CTranslate2: 文字列、ONNX Runtime: プロバイダーリスト、PyTorch: 自動判定) を無理に隠蔽せず、各エンジンの既存設定方式を維持する方針は実装リスクが最も低い。

C++ エンジン (whisper.cpp, kokoro.cpp) の GPU バックエンド選択を `WhisperCppConfig.gpu_backend` / `KokoroCppConfig.gpu_backend` として独立定義する方針も、GGML 系のビルドフラグ方式と整合している。

---

### R10: ExecutorRegistry の部分再構築 — 方針は正しいがプロパティ設計に穴

タスク単位での `rebuild_stt()` / `rebuild_tts()` とグレースフルシャットダウンの設計は適切。`SelfDisposingModel.ref_count` を活用したアンロード制御も既存の仕組みと整合している。

ただし 2.3 で指摘したプロパティ設計の穴 (translation, vad, speaker_embedding, diarization の扱い) を解決する必要がある。

---

### R11: C++ エンジン統合 — 方針は適切

既存の `Executor[ManagerT, RegistryT]` パターンに従い、新しい ModelManager / ModelRegistry 実装として追加する方針は既存アーキテクチャと完全に整合する。`HfModelFilter` による model_id ベースの自動選択で既存の per-request エンジン選択に自然に統合される。

---

## 4. 実装優先度へのフィードバック

v2 の優先度定義は概ね妥当。以下の調整を推奨:

| 変更推奨 | 理由 |
|----------|------|
| R1 を P1 に昇格 | R2 と R1 は密結合。`*BackendConfig` フィールドを追加しても、ルーティング層 (R1) がないと `backend` フィールドが使用されない。R2 + R1 を同時に P1 として実装すべき |
| R3 を R2 の直後 (P1) に維持 | 現行通りで問題なし。ただし R3 の実装時に 2.4 の検出メカニズムを先に決定する必要あり |

---

## 5. 修正推奨事項のまとめ

| # | 箇所 | 種別 | 推奨アクション |
|---|------|------|--------------|
| 1 | R6 L238 / 決定事項 L474 | ドキュメント矛盾 | STT ストリーミングの方針を統一 (非ストリーミングを推奨) |
| 2 | R4 L155 / L173 | ドキュメント矛盾 | EffectiveConfig の読み取り方式を「参照差し替え」に統一 |
| 3 | R10 L386-397 | 設計不足 | translation / vad / speaker_embedding / diarization プロパティの扱いを明記 |
| 4 | R3 L119 | 仕様不足 | 「明示的に設定」の検出メカニズムを明記 (`model_fields_set` 推奨) |
| 5 | R6 L245-252 | 実装考慮不足 | sync/async の方針を明記 |
| 6 | R4 | 記載漏れ | テスト移行 (conftest.py) の方針を追記 |
