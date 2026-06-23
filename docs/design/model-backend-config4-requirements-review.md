# v4 要件定義レビュー — 既存実装との互換性分析

本文書は `model-backend-config4-requirements.md` (v4) を既存実装と照合し、
v3 レビューで指摘された課題の解決状況と、v4 で新たに検出された課題を整理したものである。

対象コミット: d76ba3b (master)

---

## 1. v3 レビュー指摘の解決状況サマリー

| # | v3 指摘 | v4 での解決状況 | 残存リスク |
|---|---------|----------------|-----------|
| 1 | R6 STT ストリーミング — `backend=api` + `stream=True` 時のクライアント契約欠如 (重要度: 高) | **解決** — STT を `local` 固定とし、API 転送をスコープから除外 (R1, R2, R6)。互換ラッパー (選択肢 B) ではなく根本原因を排除する方針を採用 | **あり** — スコープ縮小のトレードオフ (後述 2.1) |
| 2 | R3 `model_fields_set` 実装例の内部不整合 (重要度: 中) | **誤修正 — 後方互換性リグレッション** — v3 のコードは正しかったが説明文と矛盾していたため、v4 で説明文の方に揃えてしまった。結果、デフォルト構築時でも `lang_api.model_fields_set` が常に truthy となり `chat_completion_*` フォールバックが到達不能になった (後述 2.7) | **あり (高)** |
| 3 | R4 `lifespan` マイグレーション未記載 (重要度: 低) | **解決** — `lifespan()` の `app.state.config_manager` 経由アクセス方針を追記 (L296-307) | なし |
| 4 | R10 translation フィルタの whisper.cpp 名前衝突リスク (重要度: 低) | **解決** — `TRANSLATION_CAPABLE_ENGINES` セットによるフィルタリングに変更 (L552-560) | なし |

**総評**: v3 レビューで指摘した 4 件のうち、#1, #3, #4 は適切に解決されている。しかし **#2 は誤修正** であり、v3 のコードが正しかったにもかかわらず、矛盾していた説明文の方にコードを揃えてしまったため、`chat_completion_*` フォールバックが到達不能になる後方互換性リグレッションが発生している (2.7)。

---

## 2. v4 で新たに検出された課題

### 2.1 STT `local` 固定の判断 — トレードオフの文書化不足

**重要度**: 低 (設計判断として妥当だが、文書の完全性の問題)
**箇所**: R1 (L36-63), 設計原則 6 (L21)

#### 問題の詳細

STT を `local` 固定にした判断自体は妥当である。v3 レビューで指摘した通り、`backend=api` + `stream=True` 時のレスポンス形式変化は既存クライアントの互換性を破壊する。v4 のアプローチ (根本原因の排除) は v3 レビューの選択肢 B (互換ラッパー) より安全である。

ただし、以下の点が文書化されていない:

1. **将来の STT API 転送への復帰パス**: 将来的に外部 STT API (OpenAI Whisper API, Google Cloud Speech-to-Text 等) を使用したいユースケースが発生した場合の対応方針が未記載。設計原則 6 に「STT は常にローカル推論のみ」と明記されているが、これを覆す条件 (例: ストリーミング非対応のクライアントが主要ユーザーになった場合) が定義されていない

2. **`SttBackendConfig` の存在意義**: `backend: Literal["local"]` のみを持つ `SttBackendConfig` は「将来の拡張のための構造的な予約」(L107) と説明されているが、フィールドが 1 つしかない config クラスは過剰設計の兆候でもある。TTS/LANG と構造を揃える利点と、不要な複雑性のトレードオフが明示されていない

#### 推奨

R1 の v3 変更点セクション (L61-63) の末尾に以下を追記する:

> STT API 転送の復帰は、以下のいずれかの条件が満たされた場合に再検討する:
> - `stream=True` を使用するクライアントが少数派であることが確認された場合
> - API 側がストリーミングレスポンス (SSE) をネイティブにサポートした場合
> - 非ストリーミング専用の別エンドポイントを設ける設計が合意された場合

`SttBackendConfig` については、TTS/LANG との構造的一貫性を維持する現行方針で問題ない。ただし、環境変数 `STT_BACKEND__BACKEND=api` を設定した場合のバリデーションエラーメッセージが分かりやすいものになるよう、実装時に考慮すること。

---

### 2.2 R4 ConfigManager 実装例 — `_executor_registry` の初期化欠落

**重要度**: 中
**箇所**: R4 ConfigManager の設計 (L213-241)

#### 問題の詳細

v4 の ConfigManager 実装例に `executor_registry` プロパティ (L230-231) が追加されているが、`__init__` メソッド (L215-219) に `_executor_registry` の初期化が含まれていない:

```python
class ConfigManager:
    def __init__(self, base_config: Config) -> None:
        self._base_config = base_config
        self._overrides = ConfigOverrides()
        self._effective: Config = self._merge(base_config, self._overrides)
        self._lock = threading.Lock()
        # _executor_registry の初期化が欠落

    @property
    def executor_registry(self) -> ExecutorRegistry:
        return self._executor_registry  # ← 未初期化の属性を参照
```

また、`update_overrides()` (L233-237) にも `_executor_registry` の再構築ロジックが含まれていない。R10 の `rebuild_stt()` / `rebuild_tts()` との連携が未定義である。

#### 推奨

`__init__` に `_executor_registry` の初期化を追加し、`update_overrides()` に再構築ロジックを追加する:

```python
class ConfigManager:
    def __init__(self, base_config: Config) -> None:
        self._base_config = base_config
        self._overrides = ConfigOverrides()
        self._effective: Config = self._merge(base_config, self._overrides)
        self._executor_registry = ExecutorRegistry(self._effective)
        self._lock = threading.Lock()

    def update_overrides(self, overrides: ConfigOverrides) -> None:
        with self._lock:
            self._overrides = overrides
            new_effective = self._merge(self._base_config, overrides)
            self._effective = new_effective
            # 変更されたタスクの Executor のみ再構築
            self._executor_registry.rebuild_tts(new_effective)
```

---

### 2.3 R4 ConfigManager 実装例 — `ConfigOverrides` 型の未定義

**重要度**: 中
**箇所**: R4 ConfigManager の設計 (L213-241)

#### 問題の詳細

`ConfigOverrides` は `ConfigManager.__init__()` (L216)、`update_overrides()` (L233)、`_merge()` (L239) で使用されているが、その型定義がドキュメント内に存在しない。

以下の点が不明確:

1. `ConfigOverrides` がどのフィールドを持つか (全 Config フィールドの Optional ラッパーか、バックエンド設定のみか)
2. `_merge()` の実装方針 (pydantic の `model_copy(update=...)` を使用するか、フィールド単位でオーバーライドするか)
3. `config_overrides.json` のスキーマとの関係

#### 推奨

R4 セクションに `ConfigOverrides` の型定義を追加する:

```python
class ConfigOverrides(BaseModel):
    tts_backend: TtsBackendConfig | None = None
    lang_backend: LangBackendConfig | None = None
    # STT は local 固定のため stt_backend は含めない

    def merge_into(self, base: Config) -> Config:
        updates = self.model_dump(exclude_none=True)
        return base.model_copy(update=updates)
```

---

### 2.4 R4 実装例 — `cors_allow_origins` フィールド名の誤り

**重要度**: 低
**箇所**: R4 `main.py` の ConfigManager 初期化 (L278)

#### 問題の詳細

v4 の `create_app()` 例 (L278):
```python
if config_manager.base_config.cors_allow_origins:
```

既存実装 (`main.py:182`):
```python
if config.allow_origins is not None:
```

フィールド名が `cors_allow_origins` ではなく `allow_origins` である。また、`None` チェック (`is not None`) と真偽値チェック (truthiness) の違いがあり、空リスト `[]` の場合に挙動が異なる。

#### 推奨

L278 を既存実装に合わせて修正する:

```python
if config_manager.base_config.allow_origins is not None:
```

---

### 2.5 R10 ExecutorRegistry プロパティ名 — 既存実装との不一致

**重要度**: 低
**箇所**: R10 ExecutorRegistry の構造変更 (L524-579)

#### 問題の詳細

v4 の R10 実装例で使用されているフィールド名と、既存実装のフィールド名が異なる:

| v4 の名前 | 既存実装の名前 | 箇所 |
|-----------|--------------|------|
| `_wespeaker_executor` | `_wespeaker_speaker_embedding_executor` | `registry.py:58` |
| `_pyannote_executor` | `_pyannote_diarization_executor` | `registry.py:66` |

v4 の `_build_wespeaker_executor()` / `_build_pyannote_executor()` メソッド名も同様に既存名と乖離している。

また、既存の `all_executors()` メソッド (`registry.py:105-114`) の R10 への移行方針が未記載である。

#### 推奨

実装例のフィールド名を既存実装に合わせる。あるいは、R10 のリファクタリング時に名前を短縮する方針であれば、その旨を明記する。`all_executors()` の移行についても追記する:

```python
def all_executors(self) -> tuple[Executor, ...]:
    return (
        *self._stt_executors,
        *self._tts_executors,
        self._vad_executor,
        self._wespeaker_speaker_embedding_executor,
        self._pyannote_diarization_executor,
    )
```

---

### 2.6 R6 TTS API 転送 — ループバッククライアント経由の効率性

**重要度**: 低 (将来的な最適化ポイント)
**箇所**: R6 ApiTtsForwarder (L389-416)

#### 問題の詳細

Realtime API の TTS は `get_speech_client()` (`dependencies.py:144-167`) 経由のループバック HTTP で TTS エンドポイントを呼び出す。`tts_backend=api` に切り替えた場合、リクエストフローが以下のようになる:

```
Realtime API → ループバック HTTP → TTS エンドポイント → ApiTtsForwarder → 外部 API
```

ループバッククライアントは `@lru_cache` で構築されるため、`tts_backend` の切替後もキャッシュ済みクライアントがそのまま使用される。R4 の ConfigManager 移行で `@lru_cache` が置換されれば、この問題は解消される。

ただし、ループバック経由のオーバーヘッド (ASGI transport 経由の内部 HTTP リクエスト) は残る。直接 `ApiTtsForwarder` を呼び出す方が効率的だが、ルーティングの一貫性 (全リクエストが同じエンドポイントを経由する) とのトレードオフがある。

#### 推奨

現時点では対応不要。R4 の ConfigManager 移行でキャッシュ問題は解消される。ループバックのオーバーヘッドは実測で問題になった場合に最適化を検討する。ただし、この動作を認識していることを R6 に注記しておくと実装時に役立つ:

> Realtime API の TTS はループバック HTTP 経由で TTS エンドポイントを呼び出すため、`backend=api` 時もこの経路を通る。直接 ApiTtsForwarder を呼ぶ最適化は将来検討。

---

### 2.7 R3 `model_fields_set` 修正 — 後方互換性リグレッション

**重要度**: 高
**箇所**: R3 実装例 (L144-161), v3 からの変更点 (L183-185)

#### 問題の詳細

v3 レビュー指摘 #2 では「v3 のコード (A) と説明文 (B) が矛盾している」と報告した。v4 はこの矛盾を説明文 (B) の方式 (`lang_api.model_fields_set`) に統一した。しかし、**実際に正しかったのは v3 のコード (A) の方であり、v4 は誤った方に揃えてしまった**。

pydantic v2 の `model_fields_set` の実際の挙動を検証した結果:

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

**根本原因**: `LangBackendConfig` のデフォルト値 `ApiBackendConfig(base_url=..., api_key=...)` は **明示的な引数でコンストラクタを呼び出して** いるため、この `ApiBackendConfig` インスタンスの `model_fields_set` は常に `{'base_url', 'api_key'}` を含む。ユーザーが環境変数を設定したかどうかに関係なく、`bool(lang_api.model_fields_set)` は **常に `True`** となる。

#### 影響

v4 の `resolve_lang_api_config()` (L144-161):

```python
def resolve_lang_api_config(config: Config) -> ApiBackendConfig:
    lang_api = config.lang_backend.api
    api_explicitly_set = bool(lang_api.model_fields_set)  # ← 常に True!

    if api_explicitly_set:
        return lang_api  # ← 常にここに到達

    # 以下のフォールバックは到達不能 (dead code)
    if config.chat_completion_base_url != Config.model_fields["chat_completion_base_url"].default:
        ...
```

**`CHAT_COMPLETION_BASE_URL` のみを設定して `LANG_BACKEND__API__*` を設定していないユーザーは、既存の API 接続先ではなく `http://localhost:11434/v1` (デフォルト値) に接続される。** これは後方互換性の破壊であり、既存ユーザーのサービスが停止する可能性がある。

#### v3 のコードが正しかった理由

v3 のコード (A):
```python
lang_explicitly_set = bool(config.lang_backend.model_fields_set - {"backend"})
```

- Case 1 (env vars なし): `set() - {"backend"}` → `set()` → `False` → `chat_completion_*` フォールバック ✓
- Case 2 (`LANG_BACKEND__API__*` 設定): `{"api"} - {"backend"}` → `{"api"}` → `True` → `lang_backend.api` 使用 ✓
- Case 3 (`LANG_BACKEND__BACKEND=api` のみ): `{"backend"} - {"backend"}` → `set()` → `False` → フォールバック ✓

v3 レビューで「(A) と (B) が異なるオブジェクトを検査しており矛盾する」と指摘したのは正しかったが、**修正すべきは説明文 (B) をコード (A) に合わせることであり、v4 はこれを逆にしてしまった**。

#### 推奨

R3 の実装例を v3 のコード方式に戻し、説明文の方を修正する:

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

また、L163 の説明文を以下に修正する:

> ~~ネストモデル (`LangBackendConfig.api`) の場合は `lang_backend` 自体が `model_fields_set` に含まれるため、内部フィールドの設定有無は `lang_backend.api.model_fields_set` で判定する。~~
>
> ネストモデルの検出は **親レベル** (`config.lang_backend.model_fields_set`) で行う。子レベル (`lang_backend.api.model_fields_set`) はデフォルトコンストラクタの引数が反映されるため、ユーザーが明示的に設定したかどうかを正しく判定できない。

セクション 4 の未決定事項から「`pydantic_settings.BaseSettings` でのネストモデルの `model_fields_set` の挙動検証」を削除し、本レビューの検証結果で確定したことを記載する。

---

## 3. 要件ごとの互換性評価

### R1: バックエンドルーティング層 — 適切に維持

STT `local` 固定の判断は既存のストリーミングプロトコルを完全に保護する。TTS / LANG のルーティング設計は v3 から変更なく、既存の `find_executor_for_model_or_raise()` パターンと共存する。

**互換性評価**: 既存コードへの変更なし。新規コード追加のみ。

---

### R2: タスクごとのバックエンド設定フィールド — 適切に維持

`SttBackendConfig` から `api` フィールドを除去した変更は v3 レビュー #1 の対応として整合。既存の `WhisperConfig` / `OrtOptions` は変更なし。

既存の `Config` クラス (`config.py:41-146`) に新規フィールドを追加するのみで、既存フィールドへの影響はない。

**互換性評価**: 既存の `Config` を `pydantic_settings.BaseSettings` として拡張。環境変数の名前空間 (`STT_BACKEND__*`, `TTS_BACKEND__*`, `LANG_BACKEND__*`) は既存設定と衝突しない。

---

### R3: 既存 chat_completion 設定の統合 — 後方互換性リグレッションあり

`model_fields_set` の検査対象を `ApiBackendConfig` レベルに変更したことで、デフォルト構築時でも常に truthy となり、`chat_completion_*` フォールバックが到達不能になった (2.7)。

既存実装の `chat_completion_base_url` / `chat_completion_api_key` (`config.py:121-122`) と `get_completion_client()` (`dependencies.py:126-134`) を使用している既存ユーザーは、v4 のまま実装するとサービス接続先が意図せず変更される。

**互換性評価**: v3 の親レベル検出方式 (`config.lang_backend.model_fields_set - {"backend"}`) に戻す必要がある。修正後は既存動作にフォールバック可能。

---

### R4: 実行時設定変更 — 改善あり (課題残存)

v3 レビューで指摘された `lifespan()` マイグレーションが追記された。`app.state.config_manager` 経由のアクセスパターンは `main.py:81-94` の既存コードと整合する。

ただし、2.2 (`_executor_registry` 初期化欠落)、2.3 (`ConfigOverrides` 型未定義)、2.4 (`cors_allow_origins` 名前誤り) の課題がある。

**互換性評価**: `@lru_cache` を段階的に置換する方針は安全。テスト移行例 (`conftest.py`) は既存のパッチパターン (`tests/conftest.py:62-73`) と整合する。

---

### R5: 設定変更 REST API — 適切に維持

`PUT /v1/config/stt-backend` の削除は R1 の STT `local` 固定と整合。`GET /v1/config` は引き続き STT 設定を読み取り専用で返す。

**互換性評価**: 新規エンドポイント追加のみ。既存 API に影響なし。

---

### R6: API バックエンド Forwarder — 改善あり

`ApiSttForwarder` の削除により、STT エンドポイント (`stt.py:124-173`) は一切の変更が不要となった。TTS エンドポイント (`speech.py:85-124`) への分岐追加は、既存の `def synthesize()` シグネチャを維持したまま実現可能。

TTS エンドポイントは既に `StreamingResponse` を返しており (`speech.py:107-119`)、`ApiTtsForwarder` のチャンクストリーミングパススルーとの整合性は問題ない。

**互換性評価**: STT は変更なし。TTS は `if config.tts_backend.backend == "api"` の分岐を先頭に追加するのみ。

---

### R7-R8: モデルダウンロード進捗 / WebGUI Settings — 適切に維持

v3 からの変更は R8 の STT セクションを読み取り専用に変更した点のみ。R1 と整合。

---

### R9: デバイス対応マトリクス — 変更なし

v3 と同一。既存のエンジン別設定方式を維持。

---

### R10: ExecutorRegistry の部分再構築 — 改善あり (軽微な課題残存)

`TRANSLATION_CAPABLE_ENGINES` セットの導入は v3 レビュー #4 の適切な解決策。`rebuild_stt()` に「STT は local 固定のため local/api 切替では呼ばれない」旨のコメントが追加され、意図が明確化された。

2.5 のフィールド名不一致は軽微。

**互換性評価**: 既存の `ExecutorRegistry` プロパティ (`transcription`, `translation`, `text_to_speech`, `vad`, `speaker_embedding`, `diarization`) の返却型は維持される。`vad` が単一 Executor を返すパターン (`registry.py:101-103`) も維持。

---

### R11: C++ エンジン統合 — 変更なし

v3 と同一。既存の `Executor[ManagerT, RegistryT]` パターンに従う方針。

---

## 4. 修正推奨事項のまとめ

| # | 箇所 | 重要度 | 種別 | 推奨アクション |
|---|------|--------|------|--------------|
| 1 | R3 `model_fields_set` 後方互換性リグレッション | **高** | **バグ** | v3 の親レベル検出方式 (`config.lang_backend.model_fields_set - {"backend"}`) に戻す。説明文の方を修正する |
| 2 | R1 STT `local` 固定のトレードオフ | 低 | 文書不足 | STT API 転送の復帰条件を注記する |
| 3 | R4 ConfigManager `_executor_registry` | 中 | 実装例不整合 | `__init__` に初期化を追加し、`update_overrides()` に再構築連携を追加 |
| 4 | R4 `ConfigOverrides` 型定義 | 中 | 定義欠如 | 型定義と `_merge()` の実装方針をドキュメントに追加 |
| 5 | R4 `cors_allow_origins` 名前誤り | 低 | 誤記 | `allow_origins` に修正し、`is not None` チェックに合わせる |
| 6 | R10 Executor フィールド名 | 低 | 名前不一致 | 既存の `_wespeaker_speaker_embedding_executor` / `_pyannote_diarization_executor` に合わせるか、リネーム方針を明記 |
| 7 | R6 ループバッククライアント経由の動作 | 低 | 注記不足 | Realtime API 経由の TTS API 転送パスを注記 |

---

## 5. 総合評価

v4 は v3 レビューで指摘した 4 件中 3 件 (#1, #3, #4) を適切に解決しているが、**#2 の `model_fields_set` 修正は誤修正であり後方互換性リグレッションを導入している**。v3 からの改善点と残存課題を整理する:

#### 改善された点

- **STT ストリーミング互換性の根本解決**: `local` 固定により、`stream=True` 時のレスポンス形式変化問題を完全に排除。v3 レビューの選択肢 B (互換ラッパー) ではなく根本原因の除去を選択した判断は、保守性と安全性の観点から妥当
- **設計原則 6 の追加**: 「STT ストリーミング互換性を維持する」を設計原則として明文化したことで、将来の変更時にも互換性が考慮される
- **R10 `TRANSLATION_CAPABLE_ENGINES`**: ハードコードされた文字列比較をセットベースのフィルタリングに改善し、R11 との整合性を確保
- **R4 lifespan マイグレーション**: 既存の `get_config()` / `get_executor_registry()` 直接呼び出しの移行パスが明確化

#### 必須修正 (実装前に対応が必要)

**R3 `model_fields_set` の検出方式 (2.7)**: v4 の `lang_api.model_fields_set` は `LangBackendConfig` のデフォルトコンストラクタが `ApiBackendConfig(base_url=..., api_key=...)` を明示的な引数で構築するため、ユーザーが環境変数を設定していなくても常に truthy となる。これにより `chat_completion_*` フォールバックが到達不能になり、`CHAT_COMPLETION_BASE_URL` のみを設定している既存ユーザーのサービス接続先が意図せず変更される。v3 のコード方式 (`config.lang_backend.model_fields_set - {"backend"}`) に戻し、説明文の方を修正すべき。

v3 レビュー #2 の本来の修正方針は「コードを説明文に合わせる」ではなく「説明文をコードに合わせる」であるべきだった。本レビューの pydantic v2 実行時検証により、正しい方式が確定した。セクション 4 の未決定事項「ネストモデルの `model_fields_set` の挙動検証」は本レビューで解決済みとし、削除可能。

#### 推奨修正 (実装時に対応可能)

R4 ConfigManager の実装例の不整合 (#3, #4: `_executor_registry` 初期化欠落と `ConfigOverrides` 型未定義) は実装フェーズ (P2: R4) で対処可能だが、要件定義段階で方針を明記しておくことを推奨する。

全体として、**#1 の修正を反映した上で** v4 は実装に進むために十分な完成度に達している。
