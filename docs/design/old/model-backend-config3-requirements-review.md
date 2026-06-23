# v3 要件定義レビュー — 既存実装との互換性分析

本文書は `model-backend-config3-requirements.md` (v3) を既存実装と照合し、
v2 レビューで指摘された課題の解決状況と、v3 で新たに検出された課題を整理したものである。
特に STT ストリーミング機能の互換性について詳細に分析する。

対象コミット: 0ced9a6 (master)

---

## 1. v2 レビュー指摘の解決状況サマリー

| # | v2 指摘 | v3 での解決状況 | 残存リスク |
|---|---------|----------------|-----------|
| 2.1 | R6 STT ストリーミング — ドキュメント内矛盾 | **解決** — 「STT は非ストリーミング」に統一 (L364, L387, L638) | **あり** — `stream=True` 時のクライアント契約が未定義 (後述 2.1) |
| 2.2 | R4 EffectiveConfig の読み取り方式 — 内部矛盾 | **解決** — 「書き込み時に計算し参照をアトミックに差し替える」に統一。ConfigManager 実装例を提示 (L193-221) | なし |
| 2.3 | R10 プロパティ設計の穴 | **解決** — vad / wespeaker / pyannote を個別フィールドとして管理。全プロパティの設計を明記 (L506-538) | 軽微 (後述 2.4) |
| 2.4 | R3「明示的に設定」検出問題 | **解決** — `model_fields_set` による検出メカニズムを明記。具体的な実装例を提示 (L128-151) | **あり** — 実装例に内部不整合 (後述 2.2) |
| 2.5 | R6 sync/async の不整合 | **解決** — `def` (同期) を維持。API 転送も同期 HTTP クライアントで実行する方針に統一 (L366-380) | なし |
| 2.6 | R4 テスト影響の未記載 | **解決** — テスト移行セクションを追加。conftest.py の変更方針を記載 (L276-296) | なし |

**総評**: v2 レビューで指摘した 6 件の課題のうち、5 件は根本的に解決されている。R6 の STT ストリーミング矛盾は文書レベルでは解決したが、ストリーミングクライアントとの互換性に関する新たな課題が残存する。R3 の検出メカニズムは仕様として明記されたが、実装例に不整合がある。

---

## 2. v3 で新たに検出された課題

### 2.1 STT ストリーミング — API バックエンド時の `stream=True` クライアント契約の欠如

**重要度**: 高
**箇所**: R6 ルーター側の変更 (L373-380) / 決定事項 (L638)

#### 問題の詳細

v3 は v2 の文書内矛盾（「STT ストリーミングをパススルーする」vs「STT: 非ストリーミング」）を「STT は非ストリーミング」に統一した。しかし、**`stt_backend=api` かつクライアントが `stream=True` でリクエストした場合の挙動が未定義**である。

v3 のルーター例 (L373-380):
```python
def transcription_endpoint(request, ...):
    config = config_manager.effective_config
    if config.stt_backend.backend == "api":
        return api_stt_forwarder.transcribe(request)  # ← stream パラメータを無視
    # 以下、既存のローカル処理
```

既存実装の `transcribe_file()` (`routers/stt.py:124-173`) は `stream` パラメータを受け取り、`TranscriptionRequest.stream` に設定する。Whisper ModelManager はこれに基づいて `handle_streaming_transcription_request()` を呼び、SSE (`text/event-stream`) を返す。

API 転送時、`ApiSttForwarder.transcribe()` は非ストリーミングの `TranscriptionResponse` を返す。これが `transcription_response_to_http_response()` に渡されると JSON レスポンスになる。つまり：

| 条件 | レスポンス形式 |
|------|-------------|
| `backend=local` + `stream=True` | `text/event-stream` (SSE: delta + done イベント) |
| `backend=api` + `stream=True` | `application/json` (単発 JSON) |

**同一クライアントが `stream=True` で送信している場合、バックエンド切替だけでレスポンス形式が変わる。** これはクライアント側でのパース失敗や予期しない挙動を引き起こす。

#### ローカルストリーミングの既存フロー (参考)

```
クライアント (stream=True)
    │
    ▼
transcribe_file() [routers/stt.py:124]
    │
    ├── TranscriptionRequest(stream=True) [stt.py:157-170]
    │
    ▼
whisper.model_manager.handle_transcription_request() [stt.py:171]
    │
    ├── request.stream == True → handle_streaming_transcription_request() [whisper.py:228-229]
    │   │
    │   ▼
    │   Generator[StreamingTranscriptionEvent] [whisper.py:187-223]
    │   ├── TranscriptionTextDeltaEvent (セグメントごと) [whisper.py:214-216]
    │   └── TranscriptionTextDoneEvent (最終) [whisper.py:218-220]
    │
    ▼
transcription_response_to_http_response() [stt.py:102-115]
    │
    └── StreamingResponse(format_as_sse(...), media_type="text/event-stream") [stt.py:112-115]
```

このフローは `backend=local` の場合、v3 の変更によって **一切影響を受けない** (R6 L378-380: 「以下、既存のローカル処理 (変更なし)」)。

#### 推奨

以下のいずれかの方針を v3 に明記する:

- **A (エラー返却)**: `backend=api` かつ `stream=True` の場合、400 または 422 を返す (`"Streaming is not supported when STT backend is set to 'api'"`)。クライアントに明示的に非互換を伝える
- **B (互換ラッパー)**: API 転送結果を `TranscriptionTextDeltaEvent` + `TranscriptionTextDoneEvent` のワンショット SSE シーケンスとしてラップし、ストリーミングクライアントとのワイヤーフォーマット互換性を維持する
- **C (stream パラメータ無視)**: `backend=api` 時は `stream` パラメータを無視し、常に非ストリーミングレスポンスを返す。ただし無言で挙動が変わるためクライアントの信頼性に影響する

選択肢 B が最も互換性が高い。実装コストは低い (単発結果を delta + done に変換するだけ)。選択肢 A は明示的だが既存クライアントの動作が停止する。選択肢 C は最も危険であり推奨しない。

---

### 2.2 R3 `model_fields_set` 検出 — 実装例の内部不整合

**重要度**: 中
**箇所**: R3 実装例 (L132-151)

v3 の実装例:
```python
def resolve_lang_api_config(config: Config) -> ApiBackendConfig:
    lang_api = config.lang_backend.api
    lang_explicitly_set = bool(config.lang_backend.model_fields_set - {"backend"})  # ← (A)
    ...
```

補足説明 (L151):
> ネストモデル (`LangBackendConfig.api`) の場合は `lang_backend` 自体が `model_fields_set` に含まれるため、
> 内部フィールドの設定有無は **`lang_backend.api.model_fields_set`** で判定する  ← (B)

(A) は `config.lang_backend.model_fields_set` を検査している (= `LangBackendConfig` のどのフィールドが設定されたか)。
(B) は `lang_backend.api.model_fields_set` を検査すべきと説明している (= `ApiBackendConfig` のどのフィールドが設定されたか)。

これらは **検査対象が異なるオブジェクト** であり、判定結果が異なりうる:

- ユーザーが `LANG_BACKEND__API__BASE_URL=https://...` のみを設定した場合:
  - `config.lang_backend.model_fields_set` → `{"api"}` (lang_backend レベルでは api フィールドが設定された)
  - `config.lang_backend.api.model_fields_set` → `{"base_url"}` (api レベルでは base_url が設定された)
  - (A) の `bool({"api"} - {"backend"})` → `True` → 正しく検出
- ユーザーが `LANG_BACKEND__BACKEND=api` のみを設定した場合 (api 設定は変更せず):
  - `config.lang_backend.model_fields_set` → `{"backend"}` (pydantic-settings がどう解釈するかに依存)
  - (A) の `bool({"backend"} - {"backend"})` → `False` → chat_completion_* にフォールバック (意図通り)

(A) の方式は実用上問題ない可能性が高いが、(B) の説明と矛盾している。また v3 自身が残存する未決定事項 (L652) として「`pydantic_settings.BaseSettings` でのネストモデルの `model_fields_set` の挙動検証」を挙げている。

**推奨**: 実装例を (B) の方式に合わせて修正し、以下のように変更する:

```python
def resolve_lang_api_config(config: Config) -> ApiBackendConfig:
    lang_api = config.lang_backend.api
    api_explicitly_set = bool(lang_api.model_fields_set)  # ApiBackendConfig レベルで判定

    if api_explicitly_set:
        return lang_api
    ...
```

いずれにせよ、実装時に pydantic-settings v2 のネスト環境変数読み取り時の `model_fields_set` の挙動をテストで検証する必要がある。

---

### 2.3 R4 `lifespan` / preload のマイグレーション未記載

**重要度**: 低
**箇所**: R4 `main.py` の ConfigManager 初期化 (L244-270)

v3 は `create_app()` 内の config 使用箇所を `config_manager.base_config` に置き換える方針を示しているが、既存の `lifespan()` 関数 (`main.py:81-94`) が直接 `get_config()` / `get_executor_registry()` を呼び出している:

```python
@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    config = get_config()           # ← モジュールレベル @lru_cache
    executor_registry = get_executor_registry()  # ← モジュールレベル @lru_cache
    ...
```

`ConfigManager` 移行後、`lifespan()` は `app.state.config_manager` 経由でアクセスするか、引数として受け取る必要がある。v3 の `create_app()` 例 (L247-270) にはこの移行が含まれていない。

**推奨**: R4 のテスト移行セクション (L276) の直前に、lifespan 関数の移行方針を追記する:

```python
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    config_manager = app.state.config_manager
    config = config_manager.base_config
    ...
```

---

### 2.4 R10 `translation` フィルタリング — whisper.cpp 追加時の名前衝突リスク

**重要度**: 低 (将来的なリスク)
**箇所**: R10 translation プロパティ (L518-519)

```python
@property
def translation(self) -> tuple[Executor, ...]:
    return tuple(e for e in self._stt_executors if e.name == "whisper")
```

R11 で `whisper_cpp` エンジンが追加された場合、`e.name == "whisper"` ではフィルタリングされない (`"whisper_cpp" != "whisper"`)。whisper.cpp が翻訳をサポートする場合 (whisper.cpp は翻訳タスクをサポートしている)、`translation` プロパティから除外されてしまう。

**推奨**: R10 の translation フィルタリングに R11 との整合性に関する注記を追加する。例えば:

```python
# R11 で whisper_cpp 追加時は名前リストを更新する
TRANSLATION_CAPABLE_ENGINES = {"whisper", "whisper_cpp"}
return tuple(e for e in self._stt_executors if e.name in TRANSLATION_CAPABLE_ENGINES)
```

あるいは `Executor` に `supports_translation: bool` フラグを追加する方式も検討可能。

---

## 3. STT ストリーミング機能の互換性 — 総合分析

本セクションは v3 要件に基づく STT ストリーミングの互換性を、既存の全 STT エントリーポイントについて分析する。

### 3.1 STT エントリーポイントの全体像

既存実装には STT へのエントリーポイントが 3 つ存在する:

| エントリーポイント | パス | ストリーミング対応 | 関連コード |
|-------------------|------|-------------------|-----------|
| REST 非ストリーミング | `POST /v1/audio/transcriptions` (`stream=False`) | 非対応 (単発 JSON/text) | `routers/stt.py:124-173` |
| REST ストリーミング | `POST /v1/audio/transcriptions` (`stream=True`) | SSE (`text/event-stream`) | 同上 + `whisper.py:187-223` |
| Realtime API | WebSocket / WebRTC | 非ストリーミング (ループバック経由) | `realtime/input_audio_buffer.py:154` |

### 3.2 エントリーポイント別の互換性評価

#### A. REST 非ストリーミング (`stream=False` / デフォルト)

**互換性: 完全に維持される**

- `backend=local`: 既存パスがそのまま実行される (v3 L378-380)
- `backend=api`: `ApiSttForwarder.transcribe()` が `TranscriptionResponse` (JSON) を返す。クライアントは非ストリーミングを期待しているため、レスポンス形式の変化はない

#### B. REST ストリーミング (`stream=True`)

**互換性: `backend=local` は維持。`backend=api` で破壊的変更の可能性**

- `backend=local`: 既存の Whisper ストリーミングパス (`handle_streaming_transcription_request()` → `Generator[StreamingTranscriptionEvent]` → SSE) がそのまま実行される。Parakeet は `stream=True` 時に `NotImplementedError` を送出する既存挙動も変化しない
- `backend=api`: 2.1 で分析した通り、レスポンス形式が `text/event-stream` から `application/json` に暗黙的に変化する

既存の Whisper ストリーミングプロトコル:
```
event: transcript.text.delta
data: {"type": "transcript.text.delta", "delta": "Hello", "logprobs": null}

event: transcript.text.delta
data: {"type": "transcript.text.delta", "delta": " world", "logprobs": null}

event: transcript.text.done
data: {"type": "transcript.text.done", "text": "Hello world", "logprobs": null}
```

このプロトコルを期待するクライアントは、`backend=api` 切替後に JSON レスポンスを受け取ることになり、パース失敗する。

#### C. Realtime API (WebSocket / WebRTC)

**互換性: 完全に維持される**

Realtime API の STT は `InputAudioBufferTranscriber` (`realtime/input_audio_buffer.py:115-170`) が担う。このクラスは `transcription_client.create()` (`input_audio_buffer.py:154`) を呼び出すが、これはループバック HTTP クライアント (`dependencies.py:178-200`) を経由して `/v1/audio/transcriptions` を `response_format="text"` で呼び出す。

- `stream` パラメータは設定していない (デフォルト `False`)
- `response_format="text"` を使用

したがって、Realtime API は常に非ストリーミングの REST エンドポイントを経由しており、v3 の「STT API 転送は非ストリーミング」という決定と完全に整合する。`backend=api` に切り替えた場合も、ループバック先が API 転送に切り替わるだけで、Realtime API のレスポンス形式への影響はない。

ただし、ループバッククライアントの設定更新 (`get_transcription_client()` の `@lru_cache`) は R4 の ConfigManager 移行で対応される。

### 3.3 エンジン別ストリーミング対応状況

| エンジン | 非ストリーミング | ストリーミング (SSE) | 備考 |
|----------|----------------|---------------------|------|
| Whisper (CTranslate2) | `handle_non_streaming_transcription_request()` | `handle_streaming_transcription_request()` — セグメントごとに delta イベントを yield | `whisper.py:144-231` |
| Parakeet (ONNX) | `handle_non_streaming_transcription_request()` | `NotImplementedError` 送出 | `parakeet.py:121-156` |
| whisper.cpp (将来) | 未定 | 未定 | R11 スコープ。ストリーミング対応の設計が必要 |
| API Forwarder (将来) | `transcribe()` — 単発レスポンス | **未定義** (本レビューの主要指摘事項) | R6 スコープ |

### 3.4 `TranscriptionHandler` プロトコルとの整合性

`handler_protocol.py:83-98` で定義されている `TranscriptionHandler` プロトコル:

```python
class TranscriptionHandler(Protocol):
    def handle_non_streaming_transcription_request(...) -> NonStreamingTranscriptionResponse: ...
    def handle_streaming_transcription_request(...) -> Generator[StreamingTranscriptionEvent]: ...
    def handle_transcription_request(...):
        if request.stream:
            return self.handle_streaming_transcription_request(...)
        else:
            return self.handle_non_streaming_transcription_request(...)
```

v3 の `ApiSttForwarder` は `TranscriptionHandler` プロトコルを実装しない独立クラスとして設計されている (R6 L354-358)。これは設計上正しい判断 (API 転送に `model_manager` / `model_registry` は不要) だが、`TranscriptionHandler` が定義する `stream` 分岐ロジックを ApiForwarder が持たないことが、2.1 の互換性問題の根本原因である。

### 3.5 まとめ

| 評価軸 | 互換性 | 備考 |
|--------|--------|------|
| ローカル STT 非ストリーミング | **完全互換** | 既存パスに変更なし |
| ローカル STT ストリーミング (SSE) | **完全互換** | Whisper の SSE パスに変更なし |
| API 転送 STT 非ストリーミング | **互換** | 新規パスだがレスポンス形式は一致 |
| API 転送 STT ストリーミング | **未定義 (要対応)** | `stream=True` 時のクライアント契約が欠如 |
| Realtime API STT | **完全互換** | 常に非ストリーミングで呼び出すため影響なし |
| ローカル翻訳 (translation) | **完全互換** | Whisper のみ (ストリーミング非対応)。変更なし |

---

## 4. 要件ごとの詳細レビュー (変更なし確認)

以下は v2 レビューで「適切に解決」と判定した要件が v3 でも維持されているかの確認。

### R1: バックエンドルーティング層 — 適切に維持

v2 と同一の方針。`local`/`api` をルーティング層として定義し、`local` 内部は `find_executor_for_model_or_raise()` に委譲。R1 を P1 に昇格した優先度変更 (L659) も妥当。

### R2: 設定フィールド — 適切に維持

`WhisperConfig` / `OrtOptions` を変更なしで維持。`*BackendConfig` はルーティング選択と API 転送先設定のみを保持。

### R5: 設定変更 REST API — 適切に維持

`SecretStr` のマスク方式を具体化 (`model_dump()` のデフォルト動作を利用) した点は改善。

### R9: デバイス対応マトリクス — 適切に維持

エンジン別マトリクスの方針に変更なし。

### R11: C++ エンジン統合 — 適切に維持

既存 `Executor[ManagerT, RegistryT]` パターンに従う方針に変更なし。

---

## 5. 修正推奨事項のまとめ

| # | 箇所 | 重要度 | 種別 | 推奨アクション |
|---|------|--------|------|--------------|
| 1 | R6 API 転送時の `stream=True` | 高 | 仕様欠如 | `backend=api` + `stream=True` 時の挙動を明記する。推奨: 互換ラッパーで SSE 形式を維持 (選択肢 B) |
| 2 | R3 `model_fields_set` 実装例 | 中 | 内部不整合 | L134 の検査対象を `lang_api.model_fields_set` に修正し、L151 の説明と整合させる |
| 3 | R4 lifespan マイグレーション | 低 | 記載漏れ | `lifespan()` の `get_config()` / `get_executor_registry()` を ConfigManager 経由に変更する方針を追記 |
| 4 | R10 translation フィルタ | 低 | 将来リスク | R11 の whisper.cpp 追加時に `e.name == "whisper"` フィルタが不十分になる点を注記 |

---

## 6. 総合評価

v3 は v2 レビューで指摘した 6 件中 5 件を適切に解決しており、設計文書として高い完成度に達している。特に以下の点が改善されている:

- **ConfigManager の具体化**: 実装例、スレッドセーフティ設計、テスト移行方針が明確化
- **sync/async の統一**: STT エンドポイントを `def` (同期) で維持し、API 転送も同期 HTTP クライアントを使用する方針に統一
- **R10 プロパティの完全設計**: vad / wespeaker / pyannote の個別管理と全プロパティの定義
- **実装優先度の改善**: R1 の P1 昇格は R2 との密結合を正しく反映

主要な残存課題は **R6 の STT ストリーミングクライアント契約** (#1) である。v2 の文書内矛盾は解決されたが、`stream=True` を送信するクライアントが `backend=api` 切替時にレスポンス形式の変化に遭遇する問題は未対応のまま残っている。この問題は実装フェーズ (P2: R6) で対処可能だが、要件定義段階で方針を明記しておくことを推奨する。
