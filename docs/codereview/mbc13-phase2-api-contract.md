# MBC-13 Phase 2: API契約の抜け漏れレビュー

**レビュー対象**: 設定変更REST API (config router), TTS speech router, downloads router, 及び関連APIエンドポイント  
**観点**: 入力バリデーション、エラーレスポンス、エッジケース  
**日付**: 2026-06-24  

---

## 概要

MBC実装で追加・変更されたAPIエンドポイントおよび既存エンドポイントとの統合箇所について、API契約の観点でレビューした。設定変更API (config router) のバリデーション不足、既存エンドポイントの `assert` によるバリデーション、エラーレスポンスの不整合など、複数の問題を発見した。

---

## 指摘事項

### AC-1: assert をリクエストバリデーションに使用している [中]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/routers/chat.py:236`, `src/speaches/routers/stt.py:96-98` |

**問題**: リクエストパラメータのバリデーションに `assert` 文を使用している。

```python
# chat.py:236
assert body.n is None or body.n == 1, "Multiple choices (`n` > 1) are not supported"

# stt.py:96-98
assert timestamp_granularities in TIMESTAMP_GRANULARITIES_COMBINATIONS, (
    f"{timestamp_granularities} is not a valid value for `timestamp_granularities[]`."
)
```

`python -O` (optimize mode) で実行するとすべての `assert` が除去され、バリデーションが無効化される。また、`assert` が発火した場合 `AssertionError` は FastAPI のデフォルトハンドラで HTTP 500 Internal Server Error として返される。クライアントから見ると「サーバー内部エラー」であり、バリデーションエラー (422) であることが伝わらない。

**影響**: Docker イメージ等で `PYTHONOPTIMIZE=1` が設定された場合にバリデーションが消失する。通常実行でもエラーコードが 500 になるため、クライアントがリトライ判断を誤る可能性がある。

**推奨**: `assert` を `HTTPException(status_code=422)` または pydantic の `Field`/`model_validator` に置き換える。

---

### AC-2: TTS backend=api 設定時に base_url 未設定を受け入れる [中]

| 項目 | 内容 |
|------|------|
| ファイル (型定義) | `src/speaches/config.py:41-43` |
| ファイル (API) | `src/speaches/routers/config.py:19-27` |

**問題**: `TtsBackendConfig` にはバリデーターが存在しない:

```python
class TtsBackendConfig(BaseModel):
    backend: Literal["local", "api"] = "local"
    api: ApiBackendConfig = ApiBackendConfig()  # base_url="" がデフォルト
```

PUT `/v1/config/tts-backend` で `{"backend": "api"}` を送信すると、`base_url=""` のまま設定が受け入れられる。その後 POST `/v1/audio/speech` を呼び出すと `ApiTtsForwarder.synthesize()` が `httpx.ConnectError` を発生させ、HTTP 502 が返る。

バリデーション時点 (設定変更 PUT) で拒否すべきエラーが、利用時点 (音声合成 POST) まで遅延している。

**対比**: `LangBackendConfig` はデフォルトで `base_url="http://localhost:11434/v1"` を持つため、同じ問題は発生しにくい。ただし空文字列への明示的な変更は可能。

**推奨**: `TtsBackendConfig` に `model_validator` を追加し、`backend=="api"` のときに `api.base_url` が空でないことを検証する:

```python
@model_validator(mode="after")
def validate_api_config_when_api_backend(self) -> Self:
    if self.backend == "api" and not self.api.base_url:
        raise ValueError(
            "api.base_url is required when backend is 'api'. "
            "Set TTS_BACKEND__API__BASE_URL to a valid endpoint."
        )
    return self
```

同様のバリデータを `LangBackendConfig` にも追加することを検討する。

---

### AC-3: transcription_response_to_http_response に誤った error ログがある [中]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/routers/stt.py:105` |

**問題**: `transcription_response_to_http_response` 関数の冒頭に以下のログ出力がある:

```python
def transcription_response_to_http_response(
    res: NonStreamingTranscriptionResponse | Generator[StreamingTranscriptionEvent],
) -> Response | StreamingResponse:
    logger.error(f"Unexpected streaming transcription response type: {type(res)}")  # L105
    if isinstance(res, tuple):
        ...
```

このログは `isinstance` 分岐の前に配置されているため、正常なレスポンスでも毎回 `error` レベルのログが出力される。本来は、いずれの `isinstance` にもマッチしない異常ケースでのみ出力すべき。

**影響**: 正常な STT リクエストのたびにエラーログが出力され、ログの信頼性が低下する。アラート監視システムが誤検知する可能性がある。

**推奨**: ログを `isinstance` チェインの最後（予期しない型の分岐）に移動するか、関数末尾に `else` 分岐として配置する。

---

### AC-4: chat completions の audio cache ミスが 500 エラーになる [中]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/routers/chat.py:260` |

**問題**: アシスタントメッセージの audio ID を TTLCache から取得する際、キーが存在しない場合に `KeyError` が発生する:

```python
elif message.role == "assistant" and message.audio is not None:
    transcript = cache[message.audio.id]  # KeyError → 500
```

TTLCache の TTL は 1 時間 (`AUDIO_TRANSCRIPTION_TTL_SECONDS = 3600`) であり、1 時間以上経過した会話の続きを送信すると `KeyError` → 500 Internal Server Error になる。サーバー再起動後も同様。

**影響**: クライアントは「audio_id が期限切れまたは無効」であることを知る手段がなく、500 を受け取る。

**推奨**: `cache.get(message.audio.id)` を使用し、`None` の場合は HTTP 400 または 410 (Gone) を返す:

```python
transcript = cache.get(message.audio.id)
if transcript is None:
    raise HTTPException(
        status_code=410,
        detail=f"Audio transcript for id '{message.audio.id}' has expired or does not exist.",
    )
```

---

### AC-5: SSE ストリームで sample_rate が無視される [低]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/routers/speech.py:121-125` |

**問題**: ローカル TTS の SSE ストリーム (`stream_format == "sse"`) パスでは、`sample_rate` と `response_format` パラメータが無視される:

```python
if body.stream_format == "sse":
    return StreamingResponse(
        speech_audio_events_to_sse(audio_gen_to_speech_audio_events(audio_generator)),
        media_type="text/event-stream",
    )
```

一方、通常のオーディオストリームパス (L127-133) では `stream_audio_as_formatted_bytes` に `audio_format` と `sample_rate` が渡される。API フォワーダー (`_synthesize_via_api`) でも `sample_rate` がペイロードに含まれる。

**影響**: クライアントが `stream_format=sse` と `sample_rate=16000` を同時指定した場合、`sample_rate` の指定が暗黙的に無視され、モデルのデフォルトサンプルレートで音声が返される。エラーにもならないため、クライアントは気づきにくい。

**推奨**: SSE パスでも `sample_rate` を反映するか、SSE 時に `sample_rate` 指定がある場合は 422 を返して未対応であることを明示する。意図的な設計制約であればドキュメントに記載する。

---

### AC-6: speed / temperature にバウンドバリデーションがない [低]

| 項目 | 内容 |
|------|------|
| ファイル (speed) | `src/speaches/routers/speech.py:61` |
| ファイル (temperature) | `src/speaches/routers/stt.py:69, 137` |

**問題**: `CreateSpeechRequestBody.speed` および STT エンドポイントの `temperature` パラメータに範囲バリデーションがない:

```python
# speech.py:61
speed: float = 1.0

# stt.py:69, 137
temperature: Annotated[float, Form()] = 0.0
```

OpenAI API 仕様では `speed` は 0.25〜4.0、`temperature` は 0.0〜1.0 の範囲が定義されている。

さらに、`speech.py:136` のエラーハンドリングは文字列マッチに依存している:

```python
except ValueError as e:
    if "speed must be between" in str(e):
        raise HTTPException(status_code=422, detail=str(e)) from e
    raise
```

Executor 側のエラーメッセージが変更されると、この条件に一致しなくなり 500 エラーになる。

**推奨**: `Field(ge=0.25, le=4.0)` (speed) および `Field(ge=0.0, le=1.0)` (temperature) を追加し、pydantic レベルでバリデーションする。文字列マッチのフォールバックは不要になる。ただし、speaches は OpenAI 互換を維持しつつ各エンジンの固有範囲もサポートするため、ゆるめの上限 (例: `le=10.0`) が適切な場合もある。

---

### AC-7: ダウンロード進捗 SSE のアイドルタイムアウトが大規模ダウンロード中に誤発火する可能性 [低]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/routers/downloads.py:29-49` |

**問題**: ダウンロード進捗 SSE ストリームのアイドルタイムアウト判定:

```python
idle_count = 0
max_idle = 120  # 120 × 0.25s = 30秒

while True:
    current_version = tracker.version
    if current_version != last_version:
        idle_count = 0
        ...
    else:
        idle_count += 1
        if idle_count >= max_idle:
            yield 'data: {"timeout": true}\n\n'
            break
    await asyncio.sleep(0.25)
```

`tracker.version` はファイル単位の進捗更新 (`update_files_completed`) のたびにインクリメントされる。しかし、大容量の単一ファイルダウンロード中 (`files_total=1`) やネットワークが一時的に遅延している場合、30 秒間 `version` が更新されずタイムアウトが発火する可能性がある。

**影響**: クライアントがダウンロード進捗の追跡を中断され、ダウンロード自体は継続するが進捗 SSE 接続が切断される。

**推奨**: タイムアウト時間を延長するか、ダウンロード中 (`active` なダウンロードが存在する場合) はタイムアウトを無効化する。または SSE keepalive (`:\n\n` コメントイベント) を送信してクライアント接続を維持する。

---

### AC-8: 同一モデルの重複ダウンロード要求でトラッカーエントリが上書きされる [低]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/routers/models.py:88-110`, `src/speaches/download_tracker.py:136-145` |

**問題**: POST `/v1/models/{model_id}` を同一 model_id で並行呼び出しすると、`tracker.start_download()` がエントリを上書きする:

```python
# download_tracker.py:137-144
def start_download(self, model_id: str) -> TrackedTqdm:
    with self._lock:
        self._downloads[model_id] = DownloadProgress(  # 既存エントリを上書き
            model_id=model_id,
            status=DownloadStatus.IN_PROGRESS,
            started_at=time.time(),
        )
```

最初のダウンロードの進捗状態 (files_completed, files_total) が失われ、2回目のダウンロードの状態に置き換わる。

**影響**: 進捗 SSE を監視しているクライアントの表示が不正確になる。実際のダウンロード処理 (`download_model_files_if_not_exist`) は冪等なため、機能的な問題は起きにくい。

**推奨**: `start_download()` で既に IN_PROGRESS のエントリが存在する場合は 409 Conflict を返すか、既存のトラッカーを再利用する。

---

### AC-9: GET /v1/config が SecretStr をマスクして返す [合格]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/routers/config.py:15-16` |

```python
def get_effective_config(config_manager: ConfigManagerDependency) -> dict[str, Any]:
    return config_manager.effective_config.model_dump(mode="json")
```

`model_dump(mode="json")` は pydantic の `SecretStr` を `**********` としてシリアライズする。API レスポンスにシークレット値が漏洩しないことを確認した。

`config_manager._save_overrides()` では `_secret_serializer` を使用して平文で永続化しているが、これはサーバーサイドのファイル I/O であり API レスポンスには影響しない。

---

### AC-10: APIProxyError のグローバル例外ハンドラが適切に構造化されている [合格]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/main.py:156-171` |

`APIProxyError` のハンドラは:
- `error_id` を生成しレスポンスに含める（トレーサビリティ）
- `hint` と `suggested_fixes` を構造化フィールドとして返す
- `debug` フィールドは `SPEACHES_LOG_LEVEL=DEBUG` 時のみ含める

TTS API フォワーダー (`api_tts_forwarder.py`) と chat completions proxy (`chat.py`) が適切にこの例外を使用しており、ステータスコードも元のエラーに合わせている (502, 504, 元のHTTPステータス)。

---

### AC-11: 設定変更 API のレスポンスが設計に合致 [合格]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/routers/config.py:19-38` |

PUT `/v1/config/tts-backend` と PUT `/v1/config/lang-backend` は:
- pydantic による入力バリデーション (`TtsBackendConfig`/`LangBackendConfig` のパース)
- `update_overrides()` 内でのロック取得
- 更新後の `effective_config` をレスポンスとして返す

レスポンス形式は GET `/v1/config` と同一 (`model_dump(mode="json")`) であり、クライアントは変更結果を即座に確認できる。

**注記**: 設定変更 PUT のスレッド安全性 (read-modify-write race) は Phase 4 (MBC-13-4) でレビューする。

---

## サマリー

| ID | 重要度 | 概要 | 対応 |
|----|--------|------|------|
| AC-1 | 中 | assert によるリクエストバリデーション → 500 | HTTPException(422) に置換 |
| AC-2 | 中 | TTS backend=api で base_url 空を受け入れる | model_validator 追加 |
| AC-3 | 中 | STT レスポンス変換の誤った error ログ | ログ位置修正 |
| AC-4 | 中 | chat audio cache ミスで KeyError → 500 | cache.get + HTTP 410 |
| AC-5 | 低 | SSE ストリームで sample_rate 無視 | 反映 or ドキュメント化 |
| AC-6 | 低 | speed/temperature のバウンド未定義 | Field 制約追加 |
| AC-7 | 低 | ダウンロード SSE アイドルタイムアウト誤発火 | タイムアウト延長 or 条件付き無効化 |
| AC-8 | 低 | 重複ダウンロードでトラッカー上書き | 409 Conflict or 再利用 |
| AC-9 | 合格 | SecretStr マスク | - |
| AC-10 | 合格 | APIProxyError ハンドラ | - |
| AC-11 | 合格 | 設定変更 API レスポンス | Phase 4 でスレッド安全性レビュー |

**総合評価**: MBC で追加された設定変更 API (config router) は基本的な契約を満たしているが、AC-2 (base_url 空受け入れ) のバリデーション不足が最も実用上の影響が大きい。既存エンドポイントでは AC-1 (assert バリデーション) が横断的な問題として存在し、AC-3 (誤ログ) と AC-4 (cache KeyError) も修正優先度が高い。エラーハンドリングの構造化 (APIProxyError) とシークレット保護 (SecretStr マスク) は適切に実装されている。
