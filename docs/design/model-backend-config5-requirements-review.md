# v5 要件定義レビュー — 既存実装との互換性分析

本文書は `model-backend-config5-requirements.md` (v5) を既存実装と照合し、
v4 レビューで指摘された課題の解決状況と、v5 で新たに検出された課題を整理したものである。

対象コミット: d76ba3b (master)

---

## 1. v4 レビュー指摘の解決状況サマリー

| # | v4 指摘 | 重要度 | v5 での解決状況 | 残存リスク |
|---|---------|--------|----------------|-----------|
| 1 | R3 `model_fields_set` — 子レベル (`lang_api.model_fields_set`) 使用による `chat_completion_*` フォールバック到達不能 | 高 | **解決** — v3 の親レベル検出方式 (`config.lang_backend.model_fields_set - {"backend"}`) に戻した。pydantic v2 実行時検証結果に基づく各ケースの動作テーブルを追加 (L150-216) | なし |
| 2 | R1 STT `local` 固定のトレードオフ文書化不足 | 低 | **解決** — STT API 転送の復帰条件 (3条件) を R1 に追記 (L58-64)。`SttBackendConfig` のバリデーションエラーメッセージへの配慮を R2 に追記 (L106) | なし |
| 3 | R4 ConfigManager `_executor_registry` の `__init__` での初期化欠落 | 中 | **解決** — `__init__` に `_executor_registry` 初期化を追加 (L287)。`update_overrides()` に `rebuild_tts()` 連携を追記 (L308) | なし |
| 4 | R4 `ConfigOverrides` 型の未定義 | 中 | **解決** — `ConfigOverrides` の型定義、対象フィールド、`merge_into()` メソッドを追記 (L267-275) | なし |
| 5 | R4 `cors_allow_origins` フィールド名の誤り | 低 | **解決** — `allow_origins` に修正し、`is not None` チェックに合わせた (L346) | なし |
| 6 | R10 Executor フィールド名の既存実装との不一致 | 低 | **解決** — 既存の `_wespeaker_speaker_embedding_executor` / `_pyannote_diarization_executor` に合わせた (L618-619)。`all_executors()` の移行も追記 (L666-674) | なし |
| 7 | R6 Realtime API 経由の TTS ループバック動作の注記不足 | 低 | **解決** — Realtime API 経由の TTS API 転送パスの動作を注記として追記 (L493-499) | なし |
| 8 | セクション 3: `model_fields_set` 検出メカニズムの決定事項がネストモデル子レベルと記載 | 中 | **解決** — 親レベル検出方式に修正。v4 レビューの pydantic v2 検証結果で確定済みであることを明記 (L784) | なし |
| 9 | セクション 4: `model_fields_set` の挙動検証が未決定事項に残存 | 低 | **解決** — v4 レビューで確定済みのため削除 (L789-793 に該当項目なし) | なし |

**総評**: v4 レビューで指摘した 9 件すべてが適切に解決されている。特に最重要の #1 (`model_fields_set` 後方互換性リグレッション) が正しく修正されたことで、`chat_completion_*` を使用する既存ユーザーへの影響が排除された。

---

## 2. v5 で新たに検出された課題

### 2.1 R4 `ConfigOverrides.merge_into()` — ネストモデルのマージ粒度

**重要度**: 中
**箇所**: R4 ConfigOverrides の型定義 (L267-275)

#### 問題の詳細

`ConfigOverrides.merge_into()` の実装:

```python
class ConfigOverrides(BaseModel):
    tts_backend: TtsBackendConfig | None = None
    lang_backend: LangBackendConfig | None = None

    def merge_into(self, base: Config) -> Config:
        updates = self.model_dump(exclude_none=True)
        return base.model_copy(update=updates)
```

`model_dump(exclude_none=True)` は **トップレベルの `None`** のみを除外する。`TtsBackendConfig` 内のフィールド (例: `api.base_url`) が個別に `None` であるケースでは、ネストされたオブジェクト全体が上書きされる。

これは現在の `ConfigOverrides` の定義 (`tts_backend: TtsBackendConfig | None`) では意図通りの動作である ― `tts_backend` を設定する場合は完全な `TtsBackendConfig` を渡す想定。しかし、将来的に部分更新 (例: `api.base_url` のみ変更) が必要になった場合、`merge_into()` ではフィールド単位のマージができない。

#### 影響

現時点での影響はない。REST API (R5) の `PUT /v1/config/tts-backend` は完全な `TtsBackendConfig` を受け取る設計 (L419-420) のため、部分更新の問題は発生しない。

#### 推奨

現行設計で問題ない。ただし、REST API で `PATCH` (部分更新) を提供する場合は `merge_into()` のマージ粒度を再検討する必要がある旨を注記しておくと実装時に有益:

> 現在の `merge_into()` はフィールド単位の部分更新を想定していない。REST API が `PUT` (完全置換) である限り問題ないが、`PATCH` を追加する場合はネストモデルのフィールド単位マージが必要になる。

---

### 2.2 R4 ConfigManager — `update_overrides()` で `rebuild_tts()` のみ呼び出し

**重要度**: 低
**箇所**: R4 ConfigManager の設計 (L302-308)

#### 問題の詳細

`update_overrides()` の実装例:

```python
def update_overrides(self, overrides: ConfigOverrides) -> None:
    with self._lock:
        self._overrides = overrides
        new_effective = overrides.merge_into(self._base_config)
        self._effective = new_effective
        self._executor_registry.rebuild_tts(new_effective)
```

`ConfigOverrides` は `tts_backend` と `lang_backend` の両方を保持するが、`update_overrides()` は `rebuild_tts()` のみを呼び出している。`lang_backend` の設定変更時には Executor の再構築は不要 (LANG は `api` 固定で Executor を使用しない) だが、`get_completion_client()` の再構築が必要になる。

R4 の `@lru_cache` 段階的置換テーブル (L311-319) では `get_completion_client()` を「`ConfigManager` 経由で取得。設定変更時に再構築」と記載しているが、`update_overrides()` にクライアント再構築のロジックが含まれていない。

#### 推奨

`update_overrides()` の説明に、LANG バックエンド設定変更時の API クライアント再構築についても言及する:

```python
def update_overrides(self, overrides: ConfigOverrides) -> None:
    with self._lock:
        self._overrides = overrides
        new_effective = overrides.merge_into(self._base_config)
        self._effective = new_effective
        # TTS: Executor の再構築
        self._executor_registry.rebuild_tts(new_effective)
        # LANG: API クライアントの再構築
        self._rebuild_completion_client(new_effective)
        # TTS (api mode): Speech クライアントの再構築
        self._rebuild_speech_client(new_effective)
```

ただし、これは実装時に対応可能な詳細であり、要件定義レベルで必須ではない。

---

### 2.3 R3 `resolve_lang_api_config()` — `chat_completion_base_url` のデフォルト値比較の脆弱性

**重要度**: 低
**箇所**: R3 実装例 (L186-206)

#### 問題の詳細

`resolve_lang_api_config()` の `chat_completion_*` フォールバック判定:

```python
if config.chat_completion_base_url != Config.model_fields["chat_completion_base_url"].default:
    logger.warning(...)
    return ApiBackendConfig(
        base_url=config.chat_completion_base_url,
        api_key=config.chat_completion_api_key,
    )
```

既存の `Config` クラス (`config.py:121`):

```python
chat_completion_base_url: str = "http://localhost:11434/v1"
```

`Config.model_fields["chat_completion_base_url"].default` は `"http://localhost:11434/v1"` を返す。これ自体は正しいが、ユーザーが **意図的に** `CHAT_COMPLETION_BASE_URL=http://localhost:11434/v1` (デフォルトと同じ値) を設定した場合、フォールバック判定は「未設定」と判断する。

しかし、この edge case は実用上問題にならない:
1. デフォルト値と同じ値を明示的に設定する動機がない
2. `lang_backend.api` もデフォルトで同じ `base_url` を持つため、結果は同じ
3. `model_fields_set` を使えば理論上検出可能だが、`Config` は `BaseSettings` であり環境変数パース時に全フィールドが `model_fields_set` に含まれる可能性がある (pydantic_settings の実装依存)

#### 推奨

現行設計で問題ない。この edge case は許容範囲内。

---

### 2.4 R10 `rebuild_stt()` / `rebuild_tts()` — `_graceful_shutdown()` の実装欠落

**重要度**: 低 (実装時に対応可能)
**箇所**: R10 グレースフルシャットダウン (L679-684)

#### 問題の詳細

R10 ではグレースフルシャットダウンの手順を記載しているが、`_graceful_shutdown()` の具体的な実装が欠落している:

```python
def rebuild_tts(self, config: Config) -> None:
    old = self._tts_executors
    self._tts_executors = self._build_tts_executors(config)
    self._graceful_shutdown(old)
```

グレースフルシャットダウンの説明 (L681-684):
> 1. 新 Executor リストを構築し、参照を差し替える (アトミック)
> 2. 旧 Executor の ModelManager 内の全 `SelfDisposingModel` について:
>    - `ref_count == 0`: 即座に `unload()` を呼ぶ
>    - `ref_count > 0`: 処理中のリクエストが完了するまで待機し、完了後に `unload()`
> 3. 差し替え後の新リクエストは新 Executor で処理される

`SelfDisposingModel` の `ref_count` による制御は既存実装の `ModelManager` の設計に依存する。既存の `ModelManager` はリクエスト処理中にモデルの参照カウントを管理しているため、この方針自体は実現可能だが、以下の点が未定義:

1. 「処理中のリクエストが完了するまで待機」のタイムアウト
2. タイムアウト時の挙動 (強制アンロードか、リーク許容か)
3. `_graceful_shutdown()` が同期か非同期か (ConfigManager の `update_overrides()` がロック内で呼ばれるため、非同期待機はデッドロックリスクあり)

#### 推奨

要件定義レベルでは現行の方針記述で十分。実装時に以下を決定する:
- `_graceful_shutdown()` は旧 Executor リストの参照を保持し、バックグラウンドで非同期にシャットダウンする (ロック外)
- タイムアウトは設定可能にするか、合理的なデフォルト (30秒等) を設定

---

### 2.5 R4 テスト移行例 — `create_app()` の二重呼び出し

**重要度**: 低
**箇所**: R4 テスト移行 (L385-397)

#### 問題の詳細

テスト移行例:

```python
@pytest.fixture
def app(config_manager: ConfigManager) -> FastAPI:
    app = create_app()
    app.state.config_manager = config_manager
    app.dependency_overrides[get_config_manager] = lambda: config_manager
    return app
```

v5 の `create_app()` 提案 (L335-358) では `ConfigManager` を `create_app()` **内部** で構築する設計:

```python
def create_app() -> FastAPI:
    config = Config()
    config_manager = ConfigManager(config)
    app.state.config_manager = config_manager
    ...
```

テスト移行例で `create_app()` を呼んだ後に `app.state.config_manager` を上書きすると、`create_app()` 内部で既に `ConfigManager` が構築されており、ミドルウェア設定やルーター登録は上書き前の `ConfigManager` の `base_config` に基づいて行われている。

既存のテストパターン (`conftest.py:71-73`) は `get_config` / `get_executor_registry` をパッチしてから `create_app()` を呼び出しているため、この問題は発生しない。

#### 推奨

テスト移行例を既存のパターンに合わせて修正する。`create_app()` に `config` 引数を受け取るオプションを追加するか、既存の mocker.patch パターンを維持する:

```python
@pytest_asyncio.fixture()
async def aclient_factory(mocker: MockerFixture) -> AclientFactory:
    @asynccontextmanager
    async def inner(config: Config = DEFAULT_CONFIG) -> AsyncGenerator[AsyncClient]:
        config_manager = ConfigManager(config)
        mocker.patch("speaches.main.ConfigManager", return_value=config_manager)
        # または create_app(config=config) を受け付ける設計にする
        app = create_app()
        app.dependency_overrides[get_config_manager] = lambda: config_manager
        ...
    return inner
```

この点は実装フェーズで `create_app()` のシグネチャを確定する際に解決すべきであり、要件定義レベルでは方針の注記で十分。

---

### 2.6 R6 `ApiTtsForwarder` — `httpx` 同期クライアントと FastAPI の `def` エンドポイント

**重要度**: 低
**箇所**: R6 (L489)

#### 問題の詳細

> API 転送時の HTTP クライアント呼び出しは `httpx` の同期クライアントを使用する。

TTS エンドポイント (`speech.py:86`) は `def synthesize()` (同期関数) であり、`httpx.Client` (同期) の使用は整合する。

しかし、API 転送先への HTTP 呼び出しは I/O バウンドであり、同期クライアントを使用すると FastAPI のスレッドプールスレッドをブロックする。既存のローカル推論 (`executor.model_manager.handle_speech_request()`) も CPU バウンドの同期処理であるため、同じスレッドプールを使用する点では一貫している。

ただし、API 転送はローカル推論と異なり、レイテンシが外部サービスに依存するため、高負荷時にスレッドプール枯渇のリスクがある。

#### 推奨

現行設計で問題ない。`def` エンドポイントを `async def` に変更する判断は、実測でスレッドプール枯渇が問題になった場合に検討する。要件定義で制約を強制する必要はない。

---

### 2.7 R10 プロパティの返却型 — 既存コードとの互換性確認

**重要度**: 低 (確認のみ、問題なし)
**箇所**: R10 プロパティの動的化 (L641-674)

#### 確認結果

既存の `ExecutorRegistry` プロパティの返却値と、R10 の提案を比較:

| プロパティ | 既存 (`registry.py`) | R10 提案 | 互換性 |
|-----------|---------------------|----------|--------|
| `transcription` | `(whisper, parakeet)` tuple | `tuple(self._stt_executors)` | OK — 既存呼び出し元 `find_executor_for_model_or_raise(..., executor_registry.transcription)` (`stt.py:151`) は `Iterable[T]` を受け取る |
| `translation` | `(whisper,)` tuple | `tuple(e for e in ... if e.name in TRANSLATION_CAPABLE_ENGINES)` | OK — 同上 (`stt.py:72`) |
| `text_to_speech` | `(piper, kokoro)` tuple | `tuple(self._tts_executors)` | OK — 同上 (`speech.py:91`) |
| `vad` | 単一 `Executor` | `self._vad_executor` (単一) | OK — `executor_registry.vad.model_manager.handle_vad_request()` (`stt.py:75, 155`) パターン維持 |
| `speaker_embedding` | `(wespeaker,)` tuple | `(self._wespeaker_speaker_embedding_executor,)` | OK |
| `diarization` | `(pyannote,)` tuple | `(self._pyannote_diarization_executor,)` | OK |
| `all_executors()` | 全 Executor の tuple | `(*stt, *tts, vad, wespeaker, pyannote)` | OK — `download_model_by_id()` (`registry.py:116-120`) で使用。順序変更あり (STT/TTS がリストからの展開) だが、順序に依存するコードはない |

**互換性評価**: すべてのプロパティで既存の呼び出しパターンとの互換性が維持されている。

---

## 3. 要件ごとの互換性評価

### R1: バックエンドルーティング層 — 問題なし

v4 から変更なし。STT `local` 固定の判断は既存のストリーミングプロトコルを完全に保護する。STT API 転送の復帰条件 (3条件) が新たに文書化され、設計判断のトレードオフが明確化された。

既存コードへの影響:
- `stt.py`: 変更なし (ルーティング分岐なし)
- `speech.py`: `if config.tts_backend.backend == "api"` の分岐を先頭に追加 (既存コードに影響なし)

**互換性評価**: 安全。新規コード追加のみ。

---

### R2: タスクごとのバックエンド設定フィールド — 問題なし

v4 から変更なし。既存の `Config` (`config.py:41-146`) に `stt_backend` / `tts_backend` / `lang_backend` フィールドを追加するのみ。

環境変数の名前空間:
- `STT_BACKEND__*`: 既存の `STT_MODEL_TTL` とプレフィックスが異なる (区切り文字 `__` の位置が異なる)。衝突なし
- `TTS_BACKEND__*`: 同上
- `LANG_BACKEND__*`: 既存設定に `LANG` プレフィックスなし。衝突なし

**互換性評価**: 安全。既存フィールドへの影響なし。

---

### R3: 既存 chat_completion 設定の統合 — v4 レビュー指摘が解決済み

v4 レビュー最重要指摘 (#1) が正しく解決された。親レベル検出方式 (`config.lang_backend.model_fields_set - {"backend"}`) により、以下の全ケースで正しく動作する:

| ケース | 動作 | 既存ユーザーへの影響 |
|--------|------|-------------------|
| env vars なし | `chat_completion_*` デフォルト値を使用 | なし |
| `CHAT_COMPLETION_BASE_URL` のみ設定 | フォールバック + 非推奨警告 | **既存動作を維持** (移行猶予あり) |
| `LANG_BACKEND__API__BASE_URL` のみ設定 | `lang_backend.api` を使用 | 新規設定方式を採用 |
| 両方設定 | `lang_backend.api` を優先 + 警告 | 新規方式が優先 |

既存の `get_completion_client()` (`dependencies.py:127-134`) は移行期間中そのまま維持される。

既存テスト (`conftest.py:37-38`) で `chat_completion_base_url` / `chat_completion_api_key` が直接設定されているパターンも、親レベル検出ではフォールバックパスを通るため影響なし。

**互換性評価**: 安全。後方互換性が正しく維持されている。

---

### R4: 実行時設定変更 — 改善あり (軽微な課題残存)

v4 レビューの全指摘 (#3, #4, #5) が解決された。

残存課題:
- 2.1: `merge_into()` のネストモデルマージ粒度 (中、ただし現行設計では問題なし)
- 2.2: `update_overrides()` で LANG クライアント再構築が未記載 (低)
- 2.5: テスト移行例の `create_app()` 二重呼び出し (低)

既存コードとの照合:
- `get_config()` (`dependencies.py:36-37`): `ConfigManager` シングルトンに置換。`@lru_cache` の段階的置換テーブル (L311-319) が明確
- `main.py:98` `config = get_config()`: `ConfigManager` に置換。`create_app()` 内の `config` 使用箇所 (ミドルウェア設定等) は `base_config` を参照する方針が明記 (L359-360)
- `lifespan()` (`main.py:81-94`): `app.state.config_manager` 経由のアクセス方針が追記済み (L369-375)
- `conftest.py:62-73`: テスト移行例が追記済み (L385-397)

**互換性評価**: 安全。段階的移行パスが明確。

---

### R5: 設定変更 REST API — 問題なし

v4 から変更なし。新規エンドポイント追加のみ。

`SecretStr` のマスク方式について、pydantic v2 の `model_dump(mode="json")` がデフォルトで `"**********"` を返す挙動が明記されている。これは `Config.api_key: SecretStr | None` (`config.py:72`) の既存フィールドでも同様に機能する。

既存の認証メカニズム (`dependencies.py:63-78`) との整合性も問題ない。

**互換性評価**: 安全。

---

### R6: API バックエンド Forwarder — 問題なし

v4 から実質的な変更は Realtime API 経由の TTS ループバック動作の注記追加のみ。

既存コードとの照合:
- `speech.py:85-124`: `def synthesize()` (同期関数)。`if config.tts_backend.backend == "api"` の分岐を先頭に追加する方針 (L480-487) は既存コードを壊さない
- `dependencies.py:144-167` (`get_speech_client()`): ループバック HTTP クライアント。v5 の注記 (L493-499) で `tts_backend=api` 時のフロー (`Realtime API → ループバック HTTP → TTS エンドポイント → ApiTtsForwarder → 外部 API`) が明記された

**互換性評価**: 安全。

---

### R7-R8: モデルダウンロード進捗 / WebGUI Settings — 問題なし

v4 から変更なし。新規機能追加のみ。

---

### R9: デバイス対応マトリクス — 問題なし

v3 以降変更なし。既存のエンジン別設定方式を維持するドキュメント要件。

---

### R10: ExecutorRegistry の部分再構築 — 問題なし

v4 レビュー指摘 (#6) のフィールド名不一致と `all_executors()` 移行が解決された。

既存コードとの照合:
- `registry.py:32-79`: 既存の `__init__()` で個別 Executor を構築するパターン。R10 では STT / TTS をリスト管理に変更するが、vad / wespeaker / pyannote は個別管理を維持
- `registry.py:81-103`: 既存プロパティ。R10 の提案はすべて互換 (2.7 で詳細確認済み)
- `registry.py:105-114`: 既存 `all_executors()`。R10 の新しい内部構造 (`*self._stt_executors, *self._tts_executors, ...`) に対応
- `registry.py:116-120`: `download_model_by_id()` は `all_executors()` に依存。R10 の変更で動作は変わらない

**互換性評価**: 安全。既存の呼び出しパターンが全て維持されている。

---

### R11: C++ エンジン統合 — 問題なし

v3 以降変更なし。既存の `Executor[ManagerT, RegistryT]` パターンに従う方針。

---

## 4. 修正推奨事項のまとめ

| # | 箇所 | 重要度 | 種別 | 推奨アクション |
|---|------|--------|------|--------------|
| 1 | R4 `ConfigOverrides.merge_into()` のマージ粒度 | 中 | 設計注記不足 | `PUT` (完全置換) 前提の現行設計で問題なし。`PATCH` 追加時にマージ粒度再検討が必要な旨を注記 |
| 2 | R4 `update_overrides()` の LANG クライアント再構築 | 低 | 実装例不足 | API クライアント (`completion_client`, `speech_client`) の再構築を `update_overrides()` に追記 |
| 3 | R3 `chat_completion_base_url` デフォルト値比較 | 低 | edge case | 許容範囲内。対応不要 |
| 4 | R10 `_graceful_shutdown()` の実装詳細 | 低 | 実装時決定 | タイムアウト、非同期待機の方針を実装時に決定 |
| 5 | R4 テスト移行例の `create_app()` 二重呼び出し | 低 | 実装例改善 | `create_app()` のシグネチャ確定時に解決 |
| 6 | R6 `httpx` 同期クライアントのスレッドプール | 低 | 将来最適化 | 実測で問題になった場合に検討 |

---

## 5. v4 → v5 の変更サマリー検証

v5 セクション 6 (L816-827) に v4 からの変更サマリーが記載されている。全 9 項目について、実際の変更内容との整合性を検証した:

| # | v5 記載の対応 | 実際の変更内容 | 整合性 |
|---|-------------|--------------|--------|
| 1 | R3: 親レベル検出方式に戻した | L186-206 で `config.lang_backend.model_fields_set - {"backend"}` を使用。動作テーブル (L210-216) も追加 | OK |
| 2 | R1: STT API 転送の復帰条件追記、R2: バリデーションエラーメッセージ配慮 | L58-64 に 3 条件追記、L106 にバリデーション注記 | OK |
| 3 | R4: `_executor_registry` 初期化追加 | L287 に初期化、L308 に `rebuild_tts()` 連携 | OK |
| 4 | R4: `ConfigOverrides` 型定義追加 | L267-275 に型定義、`merge_into()` 実装 | OK |
| 5 | R4: `allow_origins` に修正 | L346 で `allow_origins` + `is not None` チェック | OK |
| 6 | R10: 既存フィールド名に合わせた | L618-619, L666-674 で既存名使用 | OK |
| 7 | R6: Realtime API 経由注記追記 | L493-499 にフロー記載 | OK |
| 8 | セクション 3: 親レベル検出方式に修正 | L784 で親レベル方式を明記 | OK |
| 9 | セクション 4: 検証済み項目を削除 | 未決定事項から `model_fields_set` 検証を削除済み | OK |

**検証結果**: 変更サマリーと実際の変更内容は完全に整合している。

---

## 6. 総合評価

v5 は v4 レビューで指摘された **全 9 件の課題を適切に解決** しており、特に最重要の `model_fields_set` 後方互換性リグレッション (#1) が正しく修正された。

v5 で新たに検出された課題は全て **重要度: 中〜低** であり、いずれも実装フェーズで対応可能な詳細事項である。要件定義レベルでの修正が必要な項目はない。

### 実装準備状況

| 観点 | 評価 |
|------|------|
| 既存コードとの互換性 | 全要件で互換性が維持されている。既存の `@lru_cache` パターン、`find_executor_for_model_or_raise()` パターン、`ExecutorRegistry` プロパティパターンのすべてが保護されている |
| 設計原則の一貫性 | 6 つの設計原則が全要件に反映されている。特に「per-request エンジン選択の維持」と「STT ストリーミング互換性の維持」が一貫して適用されている |
| 移行パスの明確性 | `chat_completion_*` → `lang_backend.api` の移行ルール、`@lru_cache` → `ConfigManager` の段階的置換、テスト移行の方針が全て明記されている |
| 未決定事項の妥当性 | 残存する 6 件の未決定事項はすべて実装フェーズ以降で決定可能であり、P1 (R1, R2, R3) の実装開始を妨げない |

**結論**: v5 は実装に進むために十分な完成度に達している。P1 (R2 → R1 → R3) の実装を開始できる。
