# model-backend-config5.md レビュー

レビュー日: 2026-06-22
対象: `docs/design/model-backend-config5.md`
手法: 設計ドキュメントの各セクションを fork 元クリーン状態のソースコードと突き合わせ、v4 レビュー指摘の反映状況および新規の正確性・網羅性・矛盾の有無を検証

## v4 レビュー指摘の反映状況

| v4 指摘 | 重要度 | v5 での対応 | 判定 |
|---------|--------|-------------|------|
| A. Translation エンドポイントのカバー漏れ | 高 | Section 3.4.3 で HTTP 400 拒否方針を追加 | 解決済み |
| B. 擬似コードの返り値型が Protocol と不一致 | 中 | Section 3.4 の返り値型をユニオン型に修正 | 解決済み |
| C. 擬似コードに `**kwargs` 欠落 | 低 | Section 3.4 に `**kwargs` 追加 | 解決済み |
| D. TTS API レスポンスのデコードロジック未記述 | 中 | Section 3.4.4 で PCM デコード方針を追加 | 解決済み |
| E. `SpeakerEmbeddingHandler` 未記載 | 低 | Section 2.4 に追加 | 解決済み |
| F. Protocol 準拠でのオーバーライド理由補足 | 軽微 | Section 3.4.2 で structural typing の説明を追加 | 解決済み |

全 6 件の v4 指摘がすべて適切に反映されている。

## 正確に記述されている箇所

| Section | 内容 | 検証結果 |
|---------|------|----------|
| 2.1 | `Config`, `WhisperConfig`, `OrtOptions` の構造 | `config.py` と完全一致 |
| 2.2 | ExecutorRegistry の 7 Executor (名前, エンジン, タスク, デバイス制御) | `registry.py:32-79` と一致 |
| 2.3 | `dependencies.py` の `@lru_cache` 4 関数 | `dependencies.py:35-200` と一致 |
| 2.4 | Handler Protocol 5 種 (SpeakerEmbedding, Transcription, Translation, Speech, Vad) | `handler_protocol.py` と完全一致 |
| 2.5 | ルーター構造 (STT, Speech, Chat) | `stt.py`, `speech.py`, `chat.py` と一致 |
| 2.6 | デバイス対応マトリクス | エンジン構成と整合 |
| 3.1 | バックエンドタイプ定義 (新規コード) | 既存コードと競合なし |
| 3.2 | Config 拡張 (新規フィールド) | 既存 `Config` への追加として妥当 |
| 3.2.1 | `chat_completion_*` の影響範囲 | 下記で詳細検証済み — **全箇所正確** |
| 3.4.1 | STT `stream` / TTS `stream_format` パラメータ | `stt.py:138` / `speech.py:62` と一致 |
| 3.4.2 | Protocol structural typing の説明 | Python 仕様と合致 |
| 3.4.3 | Translation エンドポイントの参照 (`stt.py:59-87`) | `stt.py:59-87` と一致 |
| 3.5.1 | ExecutorRegistry の拡張方針 | 既存 `registry.py` 構造と整合 |
| 3.6 | Realtime WebSocket の LANG パス (ループバック間接パス) | `realtime_ws.py:89-98` と一致 |

### 3.2.1 影響範囲の詳細検証

| 対象ファイル | 設計書の記述 | 実際のコード | 判定 |
|-------------|-------------|-------------|------|
| `config.py` | フィールド削除 | L121-122 に `chat_completion_base_url` / `chat_completion_api_key` | 一致 |
| `dependencies.py` | `get_completion_client()` 変更 | L130-131 で参照 | 一致 |
| `ui/tabs/audio_chat.py` | `update_chat_model_dropdown()` 変更 | L251-253 で参照 | 一致 |
| `tests/conftest.py` | 1 箇所 | L37-38 に 1 つの `Config()` 構築 | 一致 |
| `tests/realtime_api_test.py` | 7 箇所 | grep で 14 行 = 7 ペア (base_url + api_key) | 一致 |
| `.github/workflows/test.yaml` | CI 環境変数変更 | L49-50 に `CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` | 一致 |

## 問題点

### A. Realtime RTC の `chat_completion_*` 参照漏れ (重要度: 中)

**箇所**: Section 3.2.1 / 3.6

設計書の `chat_completion_*` 影響範囲リスト (Section 3.2.1) と Realtime 分析 (Section 3.6) は `realtime_ws.py` のみに言及し、
「ループバック間接パスのため直接影響なし」と結論づけている。

しかし `realtime_rtc.py:266-270` も同様にローカルループバック経由で `completion_client` を構築している:

```python
completion_client = AsyncOpenAI(
    base_url=f"http://{config.host}:{config.port}/v1",
    api_key=config.api_key.get_secret_value() if config.api_key else "cant-be-empty",
    max_retries=0,
).chat.completions
```

`realtime_rtc.py` もループバック経由であるため `chat_completion_*` 削除の直接的影響は受けないが、
設計書の網羅性として Section 3.6 に `realtime_rtc.py` への言及を追加すべき。

### B. `realtime_rtc.py` のループバック URL 構築が `loopback_host_url` を考慮していない (重要度: 低 / 設計スコープ外)

**箇所**: 既存コード (設計書の検証過程で発見)

`realtime_ws.py:89-93` は `config.loopback_host_url` をチェックしてループバック URL を構築するが、
`realtime_rtc.py:267` は `config.host` / `config.port` を直接使用しており `loopback_host_url` を考慮しない。

これは既存コードの不整合であり本設計のスコープ外だが、Realtime 経由の LANG バックエンド切替テスト時に RTC 側で期待通り動作しない可能性がある。

### C. `get_speech_client()` / `get_transcription_client()` のキャッシュ無効化の範囲精度 (重要度: 低)

**箇所**: Section 3.5.2

設計書は `get_speech_client()` / `get_transcription_client()` のキャッシュ無効化を「TTS/STT バックエンド設定変更時」に必要と記述している。

しかしこの 2 関数が生成するクライアントはループバック用であり (`dependencies.py:144-200`)、
自サーバーの STT/TTS ルーターを経由する。ルーター側がバックエンド設定を参照して振り分けを行う設計 (Section 3.6) であれば、
クライアント自体を再構築する必要はない（URL や認証情報は変わらないため）。

キャッシュ無効化が真に必要なのは以下のケース:
- `get_completion_client()`: LANG バックエンドの base_url / api_key が変更される場合 (必須)
- `get_speech_client()` / `get_transcription_client()`: `config.loopback_host_url` や `config.api_key` が変更される場合のみ (本設計では変更対象外)

設計書の記述は保守的であり誤りではないが、実際には `get_completion_client()` のみキャッシュ無効化すれば足りる可能性が高い。
実装時に検証して整理することを推奨。

## 軽微な指摘

### D. TTS ルーター擬似コード: `stream_format="sse"` の条件位置

**箇所**: Section 3.6

TTS ルーターの擬似コード:
```python
if config.tts_backend.backend == "api":
    if stream_format == "sse":
        raise HTTPException(400, ...)
    audio_generator = executor_registry.tts_api_handler.handle_speech_request(request)
```

実際のルーター (`speech.py:86-124`) では `CreateSpeechRequestBody` を受け取り、
`SpeechRequest` を構築してから `handle_speech_request()` を呼ぶ。
擬似コードでは `request` 変数が `SpeechRequest` なのか `CreateSpeechRequestBody` なのか曖昧。
実装時に `SpeechRequest` を構築してから `handle_speech_request()` に渡す流れを明確化するとよい。

### E. `TranslationHandler` の `**kwargs` 有無

**箇所**: Section 3.4.3 との整合

`handler_protocol.py:117` の `TranslationHandler.handle_translation_request()` は `**kwargs` を持つ:
```python
def handle_translation_request(self, request: TranslationRequest, **kwargs) -> TranslationResponse: ...
```

Section 3.4.3 で Translation を API バックエンド時に HTTP 400 で拒否する方針は、ルーター側で事前チェックするため
`ApiTranslationHandler` 自体は不要とされている。この方針は整合的であり問題なし。

### F. Section 3.4.4 擬似コードの `SpeechRequest` フィールド名

**箇所**: Section 3.4.4

擬似コード:
```python
response = self._client.audio.speech.create(
    model=self._config.model_id or request.model,
    input=request.input,
    voice=request.voice,
    response_format="pcm",
)
```

`SpeechRequest` (`handler_protocol.py:31-35`) のフィールドは `text` であり `input` ではない:
```python
class SpeechRequest(BaseModel):
    model: str
    voice: str
    text: str
    speed: float
```

擬似コードの `request.input` は `request.text` であるべき。
また、`speed` パラメータが外部 API リクエストに含まれていない。

## 既存コード側の問題 (v4 レビューから継続)

`stt.py:105` の `logger.error(f"Unexpected streaming transcription response type: {type(res)}")` が
`transcription_response_to_http_response()` の冒頭でガード条件なしに毎回実行される。
正常リクエストでもエラーログが出力されるバグ。(v4 レビューで指摘済み、未修正)

## 総評

v4 レビューの全 6 指摘が適切に反映されており、ドキュメントの品質は着実に向上している。

新規の問題で実装に影響するものは:
- **A (Realtime RTC の言及漏れ)**: 網羅性の問題。実装への直接的影響は小さい（ループバック経由のため）が、設計書の正確性として修正推奨
- **F (擬似コードの `request.input` → `request.text`)**: 実装時にフィールド名を間違える原因になりうる

残りは軽微な指摘であり、設計の方向性・アーキテクチャ判断に問題はない。
既存実装との重複・矛盾は発見されなかった。設計書は実装リファレンスとして使用可能な品質に達している。
