# model-backend-config6.md レビュー

レビュー日: 2026-06-22
対象: `docs/design/model-backend-config6.md`
手法: 設計ドキュメントの各セクションを fork 元クリーン状態のソースコードと突き合わせ、v5 レビュー指摘の反映状況および新規の正確性・網羅性・重複・矛盾の有無を検証

## v5 レビュー指摘の反映状況

| v5 指摘 | 重要度 | v6 での対応 | 判定 |
|---------|--------|-------------|------|
| A. Realtime RTC の `chat_completion_*` 参照漏れ | 中 | Section 3.2.1 に RTC への言及追加、Section 3.6 に `realtime_rtc.py` のループバックパスを明記 | 解決済み |
| B. `realtime_rtc.py` の `loopback_host_url` 未考慮 | 低 (スコープ外) | Section 3.6 に既存コードの不整合として注記、未決定事項にも追加 | 解決済み |
| C. キャッシュ無効化の範囲精度 | 低 | Section 3.5.2 を精緻化: `get_completion_client()` のみ必須、他はループバック用のため不要と明記。テーブルに用途・要否・理由を記載 | 解決済み |
| D. TTS ルーター擬似コードの `request` 型の曖昧さ | 軽微 | Section 3.6 で `request_body: CreateSpeechRequestBody` と `speech_request: SpeechRequest` を明確に分離、`SpeechRequest` 構築の擬似コードを追加 | 解決済み |
| E. `TranslationHandler` の `**kwargs` 有無 | 軽微 | 情報提供的指摘のため変更不要。ルーター側で事前拒否する方針は v6 でも維持 | 対応不要 |
| F. 擬似コードの `request.input` → `request.text`、`speed` 欠落 | 軽微 | Section 3.4.4 で `request.text` に修正、`speed=request.speed` を追加 | 解決済み |

全 6 件の v5 指摘がすべて適切に反映されている。

## 正確に記述されている箇所

| Section | 内容 | 検証結果 |
|---------|------|----------|
| 2.1 | `Config`, `WhisperConfig`, `OrtOptions` の構造 | `config.py` と完全一致 |
| 2.2 | ExecutorRegistry の 7 Executor (名前, エンジン, タスク, デバイス制御) | `registry.py:32-79` と一致 |
| 2.3 | `dependencies.py` の `@lru_cache` 4 関数 | `dependencies.py:35-200` と一致 |
| 2.4 | Handler Protocol 5 種 | `handler_protocol.py` と完全一致 |
| 2.5 | ルーター構造 (STT, Speech, Chat) | `stt.py`, `speech.py`, `chat.py` と一致 |
| 2.6 | デバイス対応マトリクス | エンジン構成と整合 |
| 3.1 | バックエンドタイプ定義 (新規コード) | 既存コードと競合なし |
| 3.2 | Config 拡張 (新規フィールド) | 既存 `Config` への追加として妥当 |
| 3.2.1 | `chat_completion_*` の影響範囲 | 下記で詳細検証済み — **全箇所正確** |
| 3.2.2 | `lang_backend.backend` バリデーション | `model_validator` の使用方法は既存コード (`chat.py:77-84`) の `@model_validator` パターンと整合 |
| 3.4.1 | STT `stream` / TTS `stream_format` パラメータ | `stt.py:138` / `speech.py:63` と一致 |
| 3.4.2 | Protocol structural typing の説明 | Python 仕様と合致。`handle_transcription_request()` のデフォルト実装 (`handler_protocol.py:92-98`) が非継承時にはコピーされない点は正確 |
| 3.4.3 | Translation エンドポイントの参照 (`stt.py:59-87`) | `stt.py:59-87` と一致 |
| 3.4.4 | `SpeechRequest.text` / `speed` の正しい参照 | `handler_protocol.py:31-35` と一致。OpenAI TTS API `input` パラメータとの対応付けも正確 |
| 3.5.1 | ExecutorRegistry の拡張方針 | 既存 `registry.py` 構造と整合 |
| 3.5.2 | キャッシュ無効化の分析 | `get_completion_client()` のみ必須、ループバック系は不要の判断は `dependencies.py:144-200` の実装と整合 |
| 3.6 | Realtime WS/RTC 両方のループバックパス | `realtime_ws.py:89-98` と `realtime_rtc.py:266-270` の両方を正確に記述 |
| 3.6 | TTS ルーター擬似コードの型分離 | 既存 `speech.py:96-101` の `CreateSpeechRequestBody` → `SpeechRequest` 変換と一致 |

### 3.2.1 影響範囲の詳細検証

| 対象ファイル | 設計書の記述 | 実際のコード | 判定 |
|-------------|-------------|-------------|------|
| `config.py` | フィールド削除 | L121-122 に `chat_completion_base_url` / `chat_completion_api_key` | 一致 |
| `dependencies.py` | `get_completion_client()` 変更 | L130-131 で参照 | 一致 |
| `ui/tabs/audio_chat.py` | `update_chat_model_dropdown()` 変更 | L252-253 で参照 | 一致 |
| `tests/conftest.py` | 1 箇所 | L37-38 に 1 つの `Config()` 構築 | 一致 |
| `tests/realtime_api_test.py` | 7 箇所 | grep で 14 行 = 7 ペア (base_url + api_key) | 一致 |
| `.github/workflows/test.yaml` | CI 環境変数変更 | L49-50 に `CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` | 一致 |

## 重複分析

設計書が導入する `ApiSttHandler` / `ApiTtsHandler` は OpenAI SDK クライアントをラップし外部 API に転送する。
コードベースには類似パターンが既に存在する:

| 既存コード | パターン | 方向 |
|-----------|---------|------|
| `dependencies.py:144-167` (`get_speech_client`) | `AsyncOpenAI` → `audio.speech` | ループバック (自サーバー → 自サーバー) |
| `dependencies.py:177-200` (`get_transcription_client`) | `AsyncOpenAI` → `audio.transcriptions` | ループバック (自サーバー → 自サーバー) |
| `chat.py:100-123` (`transform_choice`) | `speech_client.create(response_format="pcm")` + PCM bytes 処理 | ループバック (自サーバー → 自サーバー) |
| `chat.py:169-204` (`AudioChatStream`) | `speech_client.create(response_format="pcm")` + base64 encode | ループバック (自サーバー → 自サーバー) |
| 新規 `ApiTtsHandler` | `_client.audio.speech.create(response_format="pcm")` + `np.frombuffer` → `Audio` | 外部転送 (自サーバー → 外部 API) |

**判定**: 概念的にオーバーラップするが、レイヤーとデータの方向が異なる。
- 既存: ループバッククライアント (自サーバーの TTS/STT ルーターに内部接続し、結果をそのままクライアントに返す)
- 新規: API 転送ハンドラ (外部 TTS/STT API に接続し、結果を `Audio` オブジェクトに変換して既存 Handler Protocol に準拠させる)

共通のヘルパー関数（例: PCM bytes → `Audio` 変換）を抽出する余地はあるが、実装量が小さく (`np.frombuffer` + 正規化の 2 行)、
現時点で DRY リファクタリングを要する水準ではない。**重複として問題なし**。

## 矛盾分析

設計書の各セクションと既存実装の間に**矛盾は発見されなかった**。

検証項目:
- 新規型定義 (`BackendType`, `TaskBackendConfig` 等) は既存の型と名前空間を共有しない
- `lang_backend.api` のデフォルト値 (`base_url="http://localhost:11434/v1"`) は既存 `chat_completion_base_url` のデフォルトと一致
- `ApiBackendConfig.api_key` のデフォルト (`SecretStr("cant-be-empty")`) は既存 `chat_completion_api_key` のデフォルトと一致
- `SpeechResponse = Generator[Audio]` の型定義は `handler_protocol.py:38` と合致し、`ApiTtsHandler` の `yield` パターンと整合
- `env_nested_delimiter="__"` の設定 (`config.py:49`) により `LANG_BACKEND__API__BASE_URL` 等の環境変数マッピングは正しく機能する
- ExecutorRegistry への API Handler 追加は既存プロパティ (`transcription`, `translation`, `text_to_speech` 等) と干渉しない
- 命名規則 (Section 6) は `handler_protocol.py` の既存 `*Handler` Protocol 命名と一貫している

## 問題点

### A. 設定変更時の API Handler 生成が rebuild 記述から漏れている (重要度: 中)

**箇所**: Section 3.5.1 / 3.5.2 / 3.3.3

Section 3.5.1 では API Handler を起動時のバックエンド設定に基づき条件付きで生成する:
```python
self._api_stt_handler: ApiSttHandler | None = None
if config.stt_backend.backend == "api":
    self._api_stt_handler = ApiSttHandler(config.stt_backend.api)
```

Section 3.3.3 は `PUT /v1/config/stt-backend` 等による実行時バックエンド切替を保証し、
Section 3.6 のルーター擬似コードでは `executor_registry.stt_api_handler.handle_transcription_request(request)` を呼ぶ。

しかし Section 3.5.2 の再構築メソッドは以下のように記述されている:
> - `ExecutorRegistry.rebuild_stt()` — STT Executor をアンロード+再構築
> - `ExecutorRegistry.rebuild_tts()` — TTS Executor をアンロード+再構築

この記述は **Executor (ローカル推論ラッパー) の再構築のみ**に言及し、API Handler の (再)生成に触れていない。

**影響**: サーバーが `stt_backend=local` で起動した場合、`_api_stt_handler` は `None`。
実行時に `stt_backend=api` へ切替えた際、選択肢 B (対象のみ再構築) では API Handler が `None` のまま残り、
ルーターが `None.handle_transcription_request()` を呼んでクラッシュする。

選択肢 A (`clear_caches()` → `ExecutorRegistry.__init__` 再実行) および選択肢 C (レジストリごと再生成) は
`__init__` の条件分岐が再評価されるため安全。問題は**選択肢 B のみ**に限定される。

**推奨**: Section 3.5.2 の rebuild メソッドの記述に「バックエンド遷移時は API Handler の (再)生成/破棄も行う」旨を追加する。
具体的には `rebuild_stt()` / `rebuild_tts()` が、変更後の `config.*_backend.backend` に基づいて:
- `local → api`: API Handler を生成し、ローカル Executor をアンロード (任意)
- `api → local`: API Handler を破棄し、ローカル Executor を再構築
- `api → api` (設定値変更): API Handler を新しい `ApiBackendConfig` で再生成

### B. STT/TTS ルーターへの `ConfigDependency` 追加が未記載 (重要度: 低-中)

**箇所**: Section 3.6 / Phase 2 (実装フェーズ 15)

設計書の擬似コードは STT/TTS ルーターで `config.stt_backend.backend` / `config.tts_backend.backend` を参照するが、
現在のルーター関数はいずれも `ConfigDependency` を注入していない:

```python
# 現状 (stt.py:124)
def transcribe_file(
    executor_registry: ExecutorRegistryDependency,
    request: Request,
    audio: AudioFileDependency,
    ...
) -> Response | StreamingResponse:

# 現状 (stt.py:63)
def translate_file(
    executor_registry: ExecutorRegistryDependency,
    audio: AudioFileDependency,
    ...
) -> Response:

# 現状 (speech.py:86)
def synthesize(
    executor_registry: ExecutorRegistryDependency,
    body: CreateSpeechRequestBody,
) -> StreamingResponse:
```

Phase 2 のステップ 15「STT / TTS ルーターのバックエンド振り分けロジック追加」は暗黙的にこの変更を含むが、
再実装リファレンスとしては `ConfigDependency` の追加を明示すべき。

実装者が気付く程度の問題であり、設計の方向性に影響はない。

### C. `tests/realtime/conftest.py:61` のコメントが影響範囲リストから漏れている (重要度: 低)

**箇所**: Section 3.2.1

`tests/realtime/conftest.py:61` に以下のコメントが存在する:
```python
# NOTE: multiprocessing.Process inherits the parent's environment, so env vars like
# CHAT_COMPLETION_BASE_URL and CHAT_COMPLETION_API_KEY are automatically available to the child.
```

`chat_completion_*` → `lang_backend` 統合に伴い、このコメントも更新が必要。
Section 3.2.1 の影響範囲リストには含まれていない。
コード動作への影響はないが、旧環境変数名が残るとメンテナンス時に混乱する。

## 軽微な指摘

### D. `stt.py:105` の誤配置 `logger.error` (既知・スコープ外)

v5 レビューで指摘済み。`transcription_response_to_http_response()` の冒頭にガード条件なしの
`logger.error(f"Unexpected streaming transcription response type: {type(res)}")` が残っており、
正常リクエストでもエラーログが出力されるバグ。本設計のスコープ外だが、ルーター変更時に併せて修正するのが望ましい。

### E. Section 3.6 TTS ルーター擬似コードでテキスト前処理が省略されている (重要度: 非常に低)

**箇所**: Section 3.6

既存 `speech.py:93-94` では `SpeechRequest` 構築前に以下の前処理を行う:
```python
body.input = strip_emojis(body.input)
body.input = strip_markdown_emphasis(body.input)
```

設計書の TTS ルーター擬似コードではこの前処理が省略されている。
API バックエンド時もこの前処理が適用されるべきか、それとも外部 API に生テキストを渡すべきかは実装時の判断になるが、
既存コードの構造上、前処理は `SpeechRequest` 構築前に行われるため両パスに自然に適用される。
擬似コードとして問題はないが、実装者の参考として記載があると親切。

## 総評

v5 レビューの全指摘が適切に反映されており、特にキャッシュ無効化の範囲分析 (Section 3.5.2) と
Realtime パスの記述 (Section 3.6) は実装判断に必要な精度に達している。

新規の問題で実装に影響するもの:
- **A (rebuild 時の API Handler 生成漏れ)**: Section 3.5.2 の rebuild 記述が Executor のみに言及し API Handler の遷移を扱っていない。選択肢 B を採用した場合にランタイムクラッシュを引き起こすため、設計書の修正を推奨
- **B (ConfigDependency 追加の未記載)**: 実装者が自然に気付く程度の欠落。再実装リファレンスとしての明示性向上のため追記を推奨するが、ブロッカーではない

既存実装との**重複は許容範囲内** (レイヤーが異なる)。
既存実装との**矛盾は発見されなかった**が、設計書内部に **A の整合性ギャップ**が存在する。
A を修正すれば、設計書は実装リファレンスとして使用可能な品質に達している。
