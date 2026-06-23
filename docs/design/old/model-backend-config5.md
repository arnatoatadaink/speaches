# STT/TTS/LANG モデルバックエンド設定 設計書 v5

前提:
- ソースコードは fork 元 (`speaches-ai/speaches`) のクリーンな状態
- v1 設計書 (`model-backend-config.md`) のレビュー (`~-review.md`) と判断記録 (`~-decisions.md`) の結果を反映
- v2 設計書 (`model-backend-config2.md`) のレビュー (`~2-review.md`) の指摘を反映
- v3 設計書 (`model-backend-config3.md`) のレビュー (`~3-review.md`) の指摘を反映
- v4 設計書 (`model-backend-config4.md`) のレビュー (`~4-review.md`) の指摘を反映
- 本ドキュメントは再実装のリファレンスとして使用する

v4 からの主な変更点:
- Section 2.4: `SpeakerEmbeddingHandler` を追加 (レビュー E)
- Section 3.4: 擬似コードの返り値型を Protocol と一致させた (レビュー B)
- Section 3.4: 擬似コードに `**kwargs` を追加 (レビュー C)
- Section 3.4.2: Protocol 準拠でメソッドを明示的に実装する理由を補足 (レビュー F)
- Section 3.4.3: Translation エンドポイントの `stt_backend=api` 時の振る舞いを追加 (レビュー A)
- Section 3.4.4: TTS API レスポンスのデコード方針を追加 (レビュー D)

## 1. 概要

STT (Speech-to-Text)、TTS (Text-to-Speech)、LANG (Language Model) の各タスクに対して、
`local` (ローカル推論) または `api` (外部API転送) をバックエンドとして選択可能にする。

- 起動オプション (環境変数) でデフォルトバックエンドを設定
- 実行時に設定変更API 経由でバックエンドを切り替え可能
- WebGUI から設定を変更可能

## 2. 現行コードの構造 (fork 元の状態)

### 2.1 Config (`config.py`)

```python
type Device = Literal["cpu", "cuda", "auto"]

class WhisperConfig(BaseModel):
    inference_device: Device = "auto"
    device_index: int | list[int] = 0
    compute_type: Quantization = "default"
    cpu_threads: int = 0
    num_workers: int = 1

class OrtOptions(BaseModel):
    exclude_providers: list[str] = ["TensorrtExecutionProvider"]
    provider_priority: dict[str, int] = {"CUDAExecutionProvider": 100}
    provider_opts: dict[str, dict[str, Any]] = {}

class Config(BaseSettings):
    whisper: WhisperConfig = WhisperConfig()
    unstable_ort_opts: OrtOptions = OrtOptions()
    chat_completion_base_url: str = "http://localhost:11434/v1"
    chat_completion_api_key: SecretStr = SecretStr("cant-be-empty")
    # ... 他フィールド省略
```

### 2.2 ExecutorRegistry (`executors/shared/registry.py`)

各エンジンの `Executor` (name + model_manager + model_registry + task) を保持:

| Executor | エンジン | タスク | デバイス制御 |
|----------|---------|--------|-------------|
| `_whisper_executor` | CTranslate2 | ASR | `WhisperConfig.inference_device` |
| `_parakeet_executor` | ONNX Runtime | ASR | `OrtOptions` |
| `_piper_executor` | ONNX Runtime | TTS | `OrtOptions` |
| `_kokoro_executor` | ONNX Runtime | TTS | `OrtOptions` |
| `_wespeaker_speaker_embedding_executor` | PyTorch (pyannote.audio) | speaker-embedding | 自動 (`torch.cuda.is_available()`) |
| `_pyannote_diarization_executor` | PyTorch (pyannote.audio) | speaker-diarization | 自動 (`torch.cuda.is_available()`) |
| `_vad_executor` | ONNX Runtime | voice-activity-detection | `OrtOptions` |

### 2.3 依存関係管理 (`dependencies.py`)

- `get_config()` — `@lru_cache` でシングルトン化
- `get_executor_registry()` — `@lru_cache` でシングルトン化
- `get_completion_client()` — `@lru_cache` でシングルトン化、`config.chat_completion_base_url` / `chat_completion_api_key` を使用
- `get_speech_client()` / `get_transcription_client()` — `@lru_cache` でシングルトン化、ループバック用

### 2.4 Handler Protocol (`executors/shared/handler_protocol.py`)

各タスクの処理インターフェースを Protocol で定義:
- `SpeakerEmbeddingHandler` — `handle_speaker_embedding_request()`
- `TranscriptionHandler` — `handle_transcription_request()` / `handle_non_streaming_transcription_request()` / `handle_streaming_transcription_request()`
- `TranslationHandler` — `handle_translation_request()`
- `SpeechHandler` — `handle_speech_request()`
- `VadHandler` — `handle_vad_request()`

### 2.5 ルーター

- `routers/stt.py` — `ExecutorRegistryDependency` 経由でローカル Executor を使用
- `routers/speech.py` — 同上
- `routers/chat.py` — `CompletionClientDependency` 経由で外部 LLM API に転送

### 2.6 デバイス対応マトリクス

| タスク | エンジン | CPU | CUDA | ROCm | Vulkan |
|--------|----------|-----|------|------|--------|
| STT (Whisper) | CTranslate2 | o | o | x (*1) | x |
| STT (Parakeet) | ONNX Runtime | o | o | o (*2) | x (*3) |
| TTS (Kokoro) | ONNX Runtime | o | o | o (*2) | x (*3) |
| TTS (Piper) | ONNX Runtime | o | o | o (*2) | x (*3) |

- (*1) CTranslate2 は ROCm 非サポート
- (*2) `onnxruntime-rocm` パッケージが必要
- (*3) Vulkan は ONNX Runtime のメインラインプロバイダーではない

## 3. 設計

### 3.1 バックエンドタイプ定義

```python
type BackendType = Literal["local", "api"]

class LocalBackendConfig(BaseModel):
    model_id: str | None = None

class ApiBackendConfig(BaseModel):
    provider: str = "openai"
    base_url: str = ""
    api_key: SecretStr = SecretStr("cant-be-empty")
    model_id: str = ""

class TaskBackendConfig(BaseModel):
    backend: BackendType = "local"
    local: LocalBackendConfig = LocalBackendConfig()
    api: ApiBackendConfig = ApiBackendConfig()
```

**v1 からの変更点**: `LocalBackendConfig` に `device` フィールドを持たない。

理由:
- デバイス制御はエンジン固有の設定で行う (Whisper は `WhisperConfig.inference_device`、ONNX 系は `OrtOptions`)
- upstream も同じ構造であり、統一的な `device` フィールドは存在しない
- エンジンごとにデバイス制御の粒度が異なる (CTranslate2 の `device_index` vs ONNX Runtime の `ExecutionProvider`)

### 3.2 Config 拡張

```python
class Config(BaseSettings):
    # 既存フィールド (維持)
    whisper: WhisperConfig = WhisperConfig()
    unstable_ort_opts: OrtOptions = OrtOptions()

    # 新規: タスクごとのバックエンド設定
    stt_backend: TaskBackendConfig = TaskBackendConfig(backend="local")
    tts_backend: TaskBackendConfig = TaskBackendConfig(backend="local")
    lang_backend: TaskBackendConfig = TaskBackendConfig(
        backend="api",
        api=ApiBackendConfig(
            base_url="http://localhost:11434/v1",
            model_id="",
        ),
    )
```

環境変数マッピング例:
```
STT_BACKEND__BACKEND=local
TTS_BACKEND__BACKEND=api
TTS_BACKEND__API__BASE_URL=https://api.openai.com/v1
TTS_BACKEND__API__API_KEY=sk-xxx
TTS_BACKEND__API__MODEL_ID=tts-1
LANG_BACKEND__API__BASE_URL=http://localhost:11434/v1
```

#### 3.2.1 `chat_completion_*` フィールドの扱い

`chat_completion_base_url` / `chat_completion_api_key` を削除し、`lang_backend.api` に統一する。

**upstream との乖離**: upstream は `chat_completion_base_url` / `chat_completion_api_key` を使用しており、
CI (`test.yaml`) でも `CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` 環境変数を使用している。
この変更により、upstream sync 時にこれらのフィールドで毎回コンフリクトが発生する。
これは `lang_backend` 統合の既知のコストとして受け入れる。

対応:
- `config.py`: `chat_completion_base_url` / `chat_completion_api_key` フィールドを削除
- `dependencies.py`: `get_completion_client()` を `lang_backend.api` を参照するよう変更
- `ui/tabs/audio_chat.py`: `update_chat_model_dropdown()` 内の `config.chat_completion_base_url` / `config.chat_completion_api_key` を `config.lang_backend.api` 参照に変更
- `tests/conftest.py` (1箇所) と `tests/realtime_api_test.py` (7箇所): `Config(...)` 構築時の `chat_completion_base_url` / `chat_completion_api_key` を `lang_backend` 経由に変更
- `.github/workflows/test.yaml`: CI 環境変数を `LANG_BACKEND__API__BASE_URL` / `LANG_BACKEND__API__API_KEY` に変更

Realtime WebSocket への影響については Section 3.6 を参照。

#### 3.2.2 `lang_backend.backend` のバリデーション

`lang_backend.backend` は `"api"` のみを許容し、`"local"` が設定された場合はバリデーションエラーとする。
理由: プロセス内 LLM 推論は本設計のスコープ外であり、ローカル推論実装が存在しない。
将来 LLM のローカル推論をサポートする場合は、このバリデーション制約を解除し、対応する Handler を追加する。

```python
class Config(BaseSettings):
    @model_validator(mode="after")
    def validate_lang_backend(self) -> Self:
        if self.lang_backend.backend == "local":
            raise ValueError("lang_backend does not support 'local' backend")
        return self
```

### 3.3 実行時設定変更メカニズム

#### 3.3.1 問題点

現在の設定は `@lru_cache` でシングルトン化されており、実行時変更不可:
- `get_config()` → `Config()` (環境変数から1回だけ読み込み)
- `get_executor_registry()` → `ExecutorRegistry(config)` (1回だけ構築)

#### 3.3.2 設定オーバーライドレイヤー

```
[環境変数] → Config (起動時デフォルト)
               |
[永続化ファイル (config_overrides.json)] → 実行時オーバーライド
               |
[有効設定] = マージ結果
```

- 起動時: 環境変数から `Config` を構築 (現行通り)
- 実行時変更: `config_overrides.json` にオーバーライド値を保存
- 設定読み出し: 環境変数ベースの値 + オーバーライド値をマージ

**`config_overrides.json` のパス**: `Config` にフィールドとして定義し、デフォルトは CWD 直下。

```python
class Config(BaseSettings):
    config_overrides_path: Path = Path("config_overrides.json")
```

**注意**: Docker コンテナ内では CWD が不定になりうるため、運用時は環境変数 `CONFIG_OVERRIDES_PATH` で絶対パスを明示的に指定することを推奨する。XDG 準拠のパスや専用の `data_dir` 設定との統合は将来の検討事項とする。

新規関数:
- `load_config_overrides(path: Path) -> dict` — ファイルが存在すれば読み込み、なければ空 dict
- `save_config_overrides(path: Path, overrides: dict) -> None` — ファイルに書き込み
- `apply_config_overrides(config: Config, overrides: dict) -> Config` — オーバーライド値をマージした Config を返す

#### 3.3.3 設定変更 API

```
GET  /v1/config                     # 現在の有効設定を取得
PUT  /v1/config/stt-backend         # STT バックエンド設定を更新
PUT  /v1/config/tts-backend         # TTS バックエンド設定を更新
PUT  /v1/config/lang-backend        # LANG バックエンド設定を更新
```

バリデーションルール:
- `lang_backend.backend` は `"api"` のみ許容 (Section 3.2.2 参照)
- `stt_backend.backend`, `tts_backend.backend` は `"local"` / `"api"` いずれも許容

設定変更時の処理フロー:
1. バリデーション (上記ルール + 型チェック)
2. `config_overrides.json` に永続化
3. 対象タスクの Executor を再構築 (→ 3.5 参照)
4. 旧モデルをアンロード

### 3.4 API バックエンド Handler 実装

`backend=api` 選択時、リクエストを外部 API に転送する Handler を追加する。
これらは `handler_protocol.py` で定義された Protocol を実装する。

```python
class ApiSttHandler:
    def __init__(self, config: ApiBackendConfig) -> None: ...
    def handle_transcription_request(
        self, request: TranscriptionRequest, **kwargs
    ) -> NonStreamingTranscriptionResponse | Generator[StreamingTranscriptionEvent]: ...
    def handle_non_streaming_transcription_request(
        self, request: TranscriptionRequest, **kwargs
    ) -> NonStreamingTranscriptionResponse: ...
    def handle_streaming_transcription_request(
        self, request: TranscriptionRequest, **kwargs
    ) -> Generator[StreamingTranscriptionEvent]: ...

class ApiTtsHandler:
    def __init__(self, config: ApiBackendConfig) -> None: ...
    def handle_speech_request(
        self, request: SpeechRequest, **kwargs
    ) -> SpeechResponse: ...
```

**命名について**: `Handler` を採用する。

理由:
- コードベースの `Executor` クラス (`executors/shared/executor.py`) は
  `name` + `model_manager` + `model_registry` + `task` を持つローカル推論ラッパーであり、
  API 転送を行うクラスとは性質が異なる
- `handler_protocol.py` の既存 Protocol (`TranscriptionHandler`, `SpeechHandler` 等) は
  全て `*Handler` 命名であり、API Handler はこれらの Protocol を実装する
- v1 review でも「Handler の方が実態に合っている」と評価済み

| クラス名 | 役割 | 配置先 |
|---------|------|--------|
| `ApiSttHandler` | 外部 STT API (OpenAI Whisper API 互換) への転送 | `executors/api_stt.py` |
| `ApiTtsHandler` | 外部 TTS API (OpenAI TTS API 互換) への転送 | `executors/api_tts.py` |

#### 3.4.1 API バックエンド使用時のストリーミング拒否

既存ルーターは以下のストリーミング機能を持つ:
- `routers/stt.py`: `stream: bool = False` パラメータ → `handle_streaming_transcription_request()`
- `routers/speech.py`: `stream_format: Literal["audio", "sse"]` パラメータ → SSE ストリーミング

`backend=api` 選択時、ストリーミングリクエストは HTTP 400 エラーで明示的に拒否する。

| ルーター | ストリーミング条件 | `backend=api` 時の振る舞い |
|---------|------------------|--------------------------|
| STT | `stream=True` | HTTP 400: "Streaming transcription is not supported with API backend" |
| TTS | `stream_format="sse"` | HTTP 400: "SSE streaming is not supported with API backend" |

理由:
- 外部 API のストリーミング仕様はプロバイダーごとに異なり、汎用的な転送が困難
- サイレントなフォールバック (非ストリーミングに変換) はクライアントの期待を裏切る
- 将来プロバイダー固有のストリーミング対応を追加する場合は、この制約を緩和する

#### 3.4.2 `ApiSttHandler` の Protocol 準拠方針

`ApiSttHandler` は `TranscriptionHandler` Protocol の 3 メソッドすべてを明示的に実装する。
ストリーミング拒否は**ルーター側** (`routers/stt.py`) で `backend=api` かつ `stream=True` の場合に HTTP 400 を返すことで実現する (Section 3.4.1)。

**明示的実装が必要な理由**: Python の Protocol は structural typing であり、`ApiSttHandler` が
`TranscriptionHandler` Protocol を継承しない場合 (structural subtyping で準拠する場合)、
Protocol 側に定義されたデフォルト実装 (`handle_transcription_request()` のディスパッチロジック等) は
自動継承されない。したがって `ApiSttHandler` は全メソッドを自前で実装する必要がある。

各メソッドの実装方針:
- `handle_transcription_request()`: `stream` パラメータに基づいて下記 2 メソッドにディスパッチ
- `handle_non_streaming_transcription_request()`: 外部 API への転送を実装
- `handle_streaming_transcription_request()`: `NotImplementedError` を送出

ルーター側でストリーミングを事前に拒否するため、`handle_streaming_transcription_request()` が呼ばれることはない。
`NotImplementedError` はルーター側のガードが漏れた場合の防御的措置として実装する。
これにより `ApiSttHandler` は `TranscriptionHandler` Protocol を型レベルで満たしつつ、
ストリーミング拒否の責務をルーターに集約する。

#### 3.4.3 Translation エンドポイントの `stt_backend=api` 時の振る舞い

`routers/stt.py` には `/v1/audio/transcriptions` に加えて `/v1/audio/translations` (`stt.py:59-87`) が存在する。
`translate_file()` は `executor_registry.translation` を使用しており、STT バックエンド設定の影響を受ける。

**方針**: `stt_backend=api` 時、Translation エンドポイントは HTTP 400 で拒否する。

```
| ルーター | エンドポイント | `stt_backend=api` 時の振る舞い |
|---------|---------------|-------------------------------|
| STT | `/v1/audio/transcriptions` | API Handler に転送 |
| STT | `/v1/audio/translations` | HTTP 400: "Translation is not supported with API backend" |
```

理由:
- OpenAI Whisper API 互換エンドポイントは transcription のみ提供し、translation エンドポイントの互換 API は一般的でない
- `ApiTranslationHandler` を追加するコストに見合うユースケースが現時点では存在しない
- Translation が必要な場合は `stt_backend=local` で使用する

将来 `ApiTranslationHandler` を追加する場合は、`ApiSttHandler` と同様の構造で `executors/api_translation.py` に実装する。

#### 3.4.4 TTS API レスポンスのデコード方針

`ApiTtsHandler.handle_speech_request()` は `SpeechResponse` (= `Generator[Audio]`) を返す必要がある。
`Audio` は `data: NDArray[float32]` + `sample_rate: int` を持つ。

外部 TTS API (OpenAI TTS API 互換) は音声データを raw bytes (mp3, opus, flac 等) で返すため、
`Audio` オブジェクトへの変換が必要。

**デコード方針**:

1. 外部 API にリクエストする際、レスポンスフォーマットとして `pcm` (raw PCM s16le) を指定する
   - OpenAI TTS API は `response_format=pcm` をサポートしており、24kHz 16-bit signed little-endian で返す
2. PCM bytes を `numpy.frombuffer(data, dtype=np.int16)` で読み込み、float32 に正規化
3. `Audio(data=normalized_array, sample_rate=24000)` を構築して yield

```python
# 擬似コード
def handle_speech_request(self, request: SpeechRequest, **kwargs) -> SpeechResponse:
    response = self._client.audio.speech.create(
        model=self._config.model_id or request.model,
        input=request.input,
        voice=request.voice,
        response_format="pcm",
    )
    pcm_bytes = response.read()
    samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    yield Audio(data=samples, sample_rate=24000)
```

**フォールバック**: プロバイダーが `pcm` フォーマットをサポートしない場合、
`soundfile` を使用してデコードする。サポートフォーマットの検出は実装時に決定する。

### 3.5 ExecutorRegistry の拡張

#### 3.5.1 API Handler の統合

`ExecutorRegistry` に API Handler を追加し、`backend` 設定に応じてルーターに提供する
Handler を切り替える。

```python
class ExecutorRegistry:
    def __init__(self, config: Config) -> None:
        # ローカル Executor (既存)
        self._whisper_executor = Executor[...]( ... )
        self._parakeet_executor = Executor[...]( ... )
        self._piper_executor = Executor[...]( ... )
        self._kokoro_executor = Executor[...]( ... )
        # ... 他の Executor

        # API Handler (新規)
        self._api_stt_handler: ApiSttHandler | None = None
        self._api_tts_handler: ApiTtsHandler | None = None
        if config.stt_backend.backend == "api":
            self._api_stt_handler = ApiSttHandler(config.stt_backend.api)
        if config.tts_backend.backend == "api":
            self._api_tts_handler = ApiTtsHandler(config.tts_backend.api)

    @property
    def stt_api_handler(self) -> ApiSttHandler | None:
        return self._api_stt_handler

    @property
    def tts_api_handler(self) -> ApiTtsHandler | None:
        return self._api_tts_handler
```

#### 3.5.2 設定変更時のモデル再ロード (MBC-15)

設定変更 API でバックエンドが変更された場合、対象タスクの Executor / Handler を
再構築し、旧モデルをアンロードする必要がある。

**必要なインフラ (新規実装)**:

1. **クライアントキャッシュの無効化** (A/B/C いずれの選択肢でも必須):

   `dependencies.py` の以下の `@lru_cache` 関数は、設定変更時にキャッシュを無効化しなければ
   新しい設定が反映されない:

   | 関数 | 用途 | 無効化が必要なケース |
   |------|------|---------------------|
   | `get_completion_client()` | LANG バックエンドの外部 LLM クライアント | LANG バックエンド設定変更時 |
   | `get_speech_client()` | TTS ループバッククライアント | TTS バックエンド設定変更時 |
   | `get_transcription_client()` | STT ループバッククライアント | STT バックエンド設定変更時 |

   これらのキャッシュを無効化しなければ、設定変更 API を呼んでもクライアントが旧設定のまま
   残り、**バックエンド切替がサイレントに no-op** となる (再起動するまで旧設定のまま)。
   特に `get_completion_client()` の無効化漏れは LANG の実行時切替を完全に無効化するため注意。

2. **STT/TTS Executor の再構築** (方針は未決定):

   - `ExecutorRegistry.rebuild_stt()` — STT Executor をアンロード+再構築
   - `ExecutorRegistry.rebuild_tts()` — TTS Executor をアンロード+再構築

**STT/TTS 再構築の方針は未決定**。以下の選択肢がある:

| 選択肢 | 内容 | 影響 |
|--------|------|------|
| A | `clear_caches()` で全キャッシュクリア → 次リクエストで全再構築 | シンプルだが全タスクに影響 |
| B | `rebuild_stt()` / `rebuild_tts()` で対象のみ再構築 | 対象限定、既存レジストリ維持 |
| C | レジストリごと破棄して再生成 | 最もクリーンだが全モデルがアンロードされる |

いずれの選択肢でも、上記 1. のクライアントキャッシュ無効化は別途必要。
選択肢 A の `clear_caches()` を採用する場合は `get_completion_client` / `get_speech_client` / `get_transcription_client` も対象に含めること。

→ 実装時に各選択肢の実コストを検証して決定する。

### 3.6 ルーターの変更

STT / TTS ルーターは、バックエンド設定に応じてローカル Executor または API Handler に
リクエストを振り分ける。

**STT ルーター (`routers/stt.py`)**:
```python
# 擬似コード
if config.stt_backend.backend == "api":
    if stream:
        raise HTTPException(400, "Streaming transcription is not supported with API backend")
    res = executor_registry.stt_api_handler.handle_transcription_request(request)
else:
    executor = find_executor_for_model_or_raise(model, ..., executor_registry.transcription)
    res = executor.model_manager.handle_transcription_request(request)
```

**STT Translation ルーター (`routers/stt.py` の `/v1/audio/translations`)**:
```python
# 擬似コード
if config.stt_backend.backend == "api":
    raise HTTPException(400, "Translation is not supported with API backend")
executor = find_executor_for_model_or_raise(model, ..., executor_registry.translation)
res = executor.model_manager.handle_translation_request(request)
```

**TTS ルーター (`routers/speech.py`)**:
```python
# 擬似コード
if config.tts_backend.backend == "api":
    if stream_format == "sse":
        raise HTTPException(400, "SSE streaming is not supported with API backend")
    audio_generator = executor_registry.tts_api_handler.handle_speech_request(request)
else:
    executor = find_executor_for_model_or_raise(model, ..., executor_registry.text_to_speech)
    audio_generator = executor.model_manager.handle_speech_request(request)
```

**LANG (`routers/chat.py`)**:
- `get_completion_client()` を `lang_backend.api` から構築するよう変更
- ルーター側のロジックは現行のまま (既に API 転送)

**Realtime WebSocket の LANG パスについて**:
`realtime_ws.py` は `chat_completion_base_url` を直接使用せず、ループバック URL 経由で
自サーバーの `chat.py` に接続する間接パスを持つ:

```
realtime_ws.py → loopback → routers/chat.py → get_completion_client() → 外部 LLM
```

このため `chat_completion_*` の削除は `realtime_ws.py` に直接的影響を与えないが (Section 3.2.1 の影響範囲リストは正しい)、
LANG の実行時バックエンド切替が Realtime セッションにも反映されるかは `get_completion_client()` のキャッシュ無効化 (Section 3.5.2) に依存する。
キャッシュが適切に無効化されれば、ループバック経由で自動的に新しい設定が使用される。

### 3.7 WebGUI 設定タブ

Gradio UI に「Settings」タブを追加:

- **STT Backend**: local / api 切替、API 設定 (base_url, api_key, model_id)
- **TTS Backend**: local / api 切替、API 設定
- **LANG Backend**: API 設定 (base_url, api_key, model_id)
- 各セクションに「Apply」ボタン → 設定変更 API を呼び出し

### 3.8 モデルダウンロード進捗表示

#### 3.8.1 CLI での進捗表示
- `huggingface_hub.snapshot_download` の tqdm 出力が適切に表示されるよう確認
- ダウンロード開始/完了のログをリッチにする (モデルサイズ、推定時間等)

#### 3.8.2 WebGUI での進捗表示
- SSE エンドポイントでダウンロード進捗をクライアントに通知
- Gradio UI 上で進捗バー表示

## 4. 実装フェーズ

### Phase 1: Config 拡張と基盤
1. `TaskBackendConfig`, `LocalBackendConfig`, `ApiBackendConfig` 型定義追加
2. `Config` に `stt_backend`, `tts_backend`, `lang_backend` フィールド追加
3. `lang_backend.backend` の `"local"` 拒否バリデーター追加
4. `chat_completion_base_url` / `chat_completion_api_key` を削除し `lang_backend.api` に統合
5. `get_completion_client()` を `lang_backend.api` 参照に変更
6. `ui/tabs/audio_chat.py` の `update_chat_model_dropdown()` を `lang_backend.api` 参照に変更
7. `tests/conftest.py` (1箇所) と `tests/realtime_api_test.py` (7箇所) の `Config(...)` 構築を更新
8. `.github/workflows/test.yaml` の CI 環境変数を更新
9. 設定オーバーライド永続化レイヤー (`config_overrides.json`)

### Phase 2: API バックエンド Handler
10. `ApiSttHandler` の実装 (OpenAI Whisper API 互換エンドポイントへの転送、Protocol 3 メソッドすべて実装)
11. `ApiTtsHandler` の実装 (OpenAI TTS API 互換エンドポイントへの転送、PCM デコード方式)
12. API Handler のストリーミングリクエスト拒否ロジック (Section 3.4.1: ルーター側で HTTP 400)
13. Translation エンドポイントの API バックエンド時拒否ロジック (Section 3.4.3: ルーター側で HTTP 400)
14. `ExecutorRegistry` への API Handler 統合
15. STT / TTS ルーターのバックエンド振り分けロジック追加

### Phase 3: 設定変更 API
16. `GET/PUT /v1/config/*` エンドポイント実装
17. クライアントキャッシュ無効化の実装 (`get_completion_client` / `get_speech_client` / `get_transcription_client` を含む)
18. 設定変更時のモデル再ロード処理 (方針を実装時に決定)
19. 設定変更のバリデーション (`lang_backend.backend="local"` 拒否を含む)

### Phase 4: モデルダウンロード進捗
20. CLI/uvicorn コンソールでの tqdm 進捗表示の改善
21. ダウンロード進捗 API (SSE)
22. WebGUI 進捗バー対応

### Phase 5: WebGUI
23. Gradio「Settings」タブの実装
24. 設定変更 UI と進捗表示の統合

### Phase 6: テストとドキュメント
25. 単体テスト (設定変更、バックエンド切替)
26. 結合テスト (WebGUI → 設定変更 → モデル再ロード)
27. ドキュメント更新

## 5. 未決定事項

- [ ] MBC-15: 設定変更時のモデル再ロード方針 (Section 3.5.2 の選択肢 A/B/C)
- [ ] ROCm 対応: `onnxruntime-rocm` パッケージの自動検出 vs 明示的設定
- [ ] Whisper の ROCm 対応が必要な場合、ONNX ベースの Whisper エンジンへの切替が必要
- [ ] 複数 GPU 環境でのデバイスインデックス指定の扱い
- [ ] `config_overrides_path` の Docker 運用時のデフォルトパス方針 (CWD 相対 vs XDG 準拠 vs `data_dir` 統合)
- [ ] TTS API レスポンスのフォールバックデコード方式 (PCM 非サポート時の `soundfile` 使用)
- [x] ~~API バックエンド使用時のストリーミング対応~~ → HTTP 400 で明示的に拒否する方針に決定 (Section 3.4.1)
- [x] ~~`lang_backend.backend="local"` の扱い~~ → バリデーションで拒否する方針に決定 (Section 3.2.2)
- [x] ~~`ApiSttHandler` の Protocol 準拠方針~~ → 3 メソッドすべて実装、ストリーミング拒否はルーター側に決定 (Section 3.4.2)
- [x] ~~Translation エンドポイントの `stt_backend=api` 時の扱い~~ → HTTP 400 で拒否する方針に決定 (Section 3.4.3)
- [x] ~~TTS API レスポンスのデコード方式~~ → PCM フォーマット指定 + float32 正規化に決定 (Section 3.4.4)

## 6. 命名規則

本設計で導入するクラス/関数の命名方針:

| 概念 | 命名 | 理由 |
|------|------|------|
| ローカル推論ラッパー | `Executor` | 既存の `executors/shared/executor.py` に準拠 |
| API 転送クラス | `Api{Stt,Tts}Handler` | 既存の `*Handler` Protocol に準拠 |
| タスク処理インターフェース | `*Handler` Protocol | 既存の `handler_protocol.py` に準拠 |
| デバイス型 | `Device` | upstream と同一 (`type Device = Literal["cpu", "cuda", "auto"]`) |

## 7. フォローアップ

- `model-backend-config-decisions.md` の命名方針 (`Handler` → `Executor`, `Device` → `DeviceType`) は
  本設計で意図的に覆されている (Section 6 参照)。decisions doc を v3 の方針に合わせて更新すること。
