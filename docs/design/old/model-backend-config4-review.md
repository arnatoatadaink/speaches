# model-backend-config4.md レビュー

レビュー日: 2026-06-22
対象: `docs/design/model-backend-config4.md`
手法: 設計ドキュメントの各セクションを fork 元クリーン状態のソースコードと突き合わせ、記述の正確性・網羅性・矛盾の有無を検証

## 正確に記述されている箇所

| Section | 内容 | 検証結果 |
|---------|------|----------|
| 2.1 | `Config`, `WhisperConfig`, `OrtOptions` の構造 | `config.py` と完全一致 |
| 2.2 | ExecutorRegistry の 7 Executor | `registry.py` と一致。VAD タスク名 `voice-activity-detection` も正確 |
| 2.3 | `dependencies.py` の `@lru_cache` 4 関数 | 一致 |
| 2.4 | Handler Protocol 4 種 | `handler_protocol.py` と一致 |
| 2.5 | ルーター構造 | `stt.py`, `speech.py`, `chat.py` と一致 |
| 3.2.1 | `chat_completion_*` の影響範囲 | 下記で詳細検証済み — **全箇所正確** |
| 3.4.1 | STT `stream` / TTS `stream_format` パラメータ | `stt.py:138` / `speech.py:63` と一致 |
| 3.6 | `realtime_ws.py` が `chat_completion_*` を直接使用しない | grep で確認、正確 |

### 3.2.1 影響範囲の詳細検証

| 対象ファイル | 設計書の記述 | 実際のコード | 判定 |
|-------------|-------------|-------------|------|
| `config.py` | フィールド削除 | L121-122 に `chat_completion_base_url` / `chat_completion_api_key` | 一致 |
| `dependencies.py` | `get_completion_client()` 変更 | L130-131 で参照 | 一致 |
| `ui/tabs/audio_chat.py` | `update_chat_model_dropdown()` 変更 | L252-253 で参照 | 一致 |
| `tests/conftest.py` | 1 箇所 | L37-38 に 1 つの `Config()` 構築 | 一致 |
| `tests/realtime_api_test.py` | 7 箇所 | grep で 14 行 = 7 ペア (base_url + api_key) | 一致 |
| `.github/workflows/test.yaml` | CI 環境変数変更 | L49-50 に `CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` | 一致 |

## 問題点

### A. Translation エンドポイントのカバー漏れ (重要度: 高)

**箇所**: Section 3.4 / 3.6

`stt.py` には `/v1/audio/transcriptions` だけでなく `/v1/audio/translations` (`stt.py:59-87`) もある。
`ApiSttHandler` は `TranscriptionHandler` Protocol のみ実装するが、`stt_backend=api` 時の translation エンドポイントの振る舞いが未定義。

現行コード `translate_file()` は `executor_registry.translation` を使用しており (`stt.py:72`)、backend 設定の影響を受けるかどうか不明。

**対応案** (いずれかを Section 3.4 に明記):
1. Translation は `stt_backend=api` 時に HTTP 400 で拒否
2. `ApiTranslationHandler` を追加し API 転送を実装
3. Translation は常にローカル Executor を使用 (意図的スコープ外として明記)

### B. 擬似コードの返り値型が Protocol と不一致 (重要度: 中)

**箇所**: Section 3.4

設計ドキュメントの `ApiSttHandler`:
```python
def handle_transcription_request(
    self, request: TranscriptionRequest
) -> NonStreamingTranscriptionResponse: ...
```

実際の `TranscriptionHandler` Protocol (`handler_protocol.py:92-94`):
```python
def handle_transcription_request(
    self, request: TranscriptionRequest, **kwargs
) -> NonStreamingTranscriptionResponse | Generator[StreamingTranscriptionEvent]: ...
```

返り値型が `NonStreamingTranscriptionResponse` vs `NonStreamingTranscriptionResponse | Generator[StreamingTranscriptionEvent]` で異なる。
Protocol 準拠を謳う以上、擬似コードもユニオン型にすべき。

### C. 擬似コードに `**kwargs` が欠落 (重要度: 低)

**箇所**: Section 3.4

Protocol のすべてのメソッドは `**kwargs` を持つが、`ApiSttHandler` / `ApiTtsHandler` の擬似コードでは省略されている。
実装時に Protocol を満たさない可能性がある。ただし擬似コードレベルの省略として許容可能。

### D. `SpeechResponse = Generator[Audio]` の変換ロジック未記述 (重要度: 中)

**箇所**: Section 3.4

`ApiTtsHandler.handle_speech_request()` は `SpeechResponse` (= `Generator[Audio]`) を返す必要がある。
外部 API からの bytes レスポンスを `Audio` オブジェクト (`data: NDArray[float32]` + `sample_rate: int`) に
変換するロジックへの言及がない。API レスポンスのデコード方法に設計上の判断が必要。

### E. Section 2.4 で `SpeakerEmbeddingHandler` が未記載 (重要度: 低)

**箇所**: Section 2.4

「各タスクの処理インターフェースを Protocol で定義」と述べているが、`SpeakerEmbeddingHandler` (`handler_protocol.py:25-28`) が一覧から漏れている。本設計のスコープ外だが、現行コードの網羅的記述としては不完全。

## 軽微な指摘

### F. `handle_transcription_request()` のオーバーライド理由の補足

Section 3.4.2 で `handle_transcription_request()` を `ApiSttHandler` 側で再実装すると記述しているが、
`TranscriptionHandler` Protocol に既にデフォルト実装がある (`handler_protocol.py:92-98`)。
ディスパッチロジックが同一なら、明示的にオーバーライドする必要性を補足するとよい。

参考: Python の Protocol はstructural typing であり、具象クラスが Protocol を継承しない場合、
デフォルト実装は自動継承されない。この点を理由として明記すると実装者にとって分かりやすい。

## 既存コード側の問題 (設計と無関係)

`stt.py:105` の `logger.error(f"Unexpected streaming transcription response type: {type(res)}")` が
`transcription_response_to_http_response()` の冒頭でガード条件なしに毎回実行される。
正常リクエストでもエラーログが出力されるバグ。

## 総評

既存実装の記述は検証した全箇所で正確。影響範囲 (Section 3.2.1) のファイル・箇所数も正確。
最も重要な問題は **A (Translation エンドポイントの未定義)** で、実装時に意思決定が必要。
B/D は擬似コードレベルの不整合で実装の方向性には影響しないが、リファレンスとしての正確性のために修正推奨。
