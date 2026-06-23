# model-backend-config3.md レビュー

レビュー日: 2026-06-22
対象: `docs/design/model-backend-config3.md` (v3 設計書)
観点: 既存実装との重複・矛盾・ギャップ

## 総合判定

- Section 2 (現行コードの構造) の記述は**正確**
- Section 3 (設計) は既存コードとの**重複はない** (設計で導入する要素はすべて未実装)
- **ギャップ (漏れ) が 3 件**ある (うち 1 件は実装時にブロッカーとなる)

---

## A. 正確な記述 (確認済み)

| セクション | 確認結果 |
|---|---|
| 2.1 Config | `config.py:121-122` の `chat_completion_base_url`/`chat_completion_api_key` 含め正確 |
| 2.2 ExecutorRegistry | `registry.py` の 7 Executor すべて一致 |
| 2.3 依存関係管理 | `dependencies.py` の `@lru_cache` 構造、3 クライアント (`completion`/`speech`/`transcription`) 一致 |
| 2.4 Handler Protocol | `handler_protocol.py` の Protocol 定義すべて一致 |
| 2.5 ルーター構造 | `stt.py`→ExecutorRegistry、`speech.py`→ExecutorRegistry、`chat.py`→CompletionClient 一致 |
| 3.2.1 影響範囲 | `conftest.py` 1 箇所、`realtime_api_test.py` 7 箇所、`audio_chat.py` 2 箇所、`dependencies.py` 2 箇所、`test.yaml` 2 箇所 — **すべて正確** |

## B. 既存実装との重複

**なし。** `/v1/config` エンドポイント、`TaskBackendConfig`、`config_overrides.json` レイヤー等、設計で導入する要素はすべて現時点で存在しない。

## C. ギャップ (3 件)

### C-1. LANG バックエンド実行時切替のキャッシュ無効化が欠落 (重要度: 高)

**問題**: Section 3.5.2 の `clear_caches()` は `get_config` / `get_executor_registry` のキャッシュクリアしか言及していないが、以下の関数も `@lru_cache` でシングルトン化されている:

| 関数 | ファイル:行 | 影響 |
|---|---|---|
| `get_completion_client()` | `dependencies.py:126` | LANG バックエンド切替が効かない |
| `get_speech_client()` | `dependencies.py:144` | TTS ループバッククライアントが更新されない |
| `get_transcription_client()` | `dependencies.py:177` | STT ループバッククライアントが更新されない |

`PUT /v1/config/lang-backend` を実装しても、`get_completion_client` のキャッシュを無効化しなければ **LANG の実行時切替がサイレントに no-op** となる (再起動するまで旧設定のまま)。STT/TTS のループバッククライアントも同様。

**推奨**: Section 3.5.2 の選択肢 A/B/C の記述に `get_completion_client` / `get_speech_client` / `get_transcription_client` のキャッシュクリアを明示的に含める。

### C-2. Realtime WebSocket の LANG パスが未記載 (重要度: 中)

**問題**: `realtime_ws.py:94` は `chat_completion_base_url` を直接使わず、**ループバック URL** で自サーバーの `chat.py` に接続している:

```python
# realtime_ws.py:94-98
completion_client = AsyncOpenAI(
    base_url=loopback_base_url,  # 自サーバーに戻る
    api_key=config.api_key.get_secret_value() if config.api_key else "cant-be-empty",
    max_retries=0,
).chat.completions
```

間接経路: `realtime → loopback → chat.py → get_completion_client() → 外部 LLM`

このため:
- `chat_completion_*` 削除の**直接的影響は受けない** (Section 3.2.1 の影響範囲リストは正しい)
- ただし、LANG 実行時切替が Realtime でも効くかどうかは **C-1 の解決に依存**する
- この間接パスの存在が設計書のどこにも記載されていないため、実装者が Realtime の LANG パスを見落とすリスクがある

**推奨**: Section 3.2.1 または Section 3.6 に Realtime WebSocket のループバック間接パスについて注記を追加する。

### C-3. ApiSttHandler が TranscriptionHandler Protocol を完全に満たさない (重要度: 低)

**問題**: Section 3.4 の `ApiSttHandler` は `handle_transcription_request()` のみ定義しているが、`TranscriptionHandler` Protocol (`handler_protocol.py:83-98`) は 3 メソッドを要求する:

```python
class TranscriptionHandler(Protocol):
    def handle_non_streaming_transcription_request(...) -> NonStreamingTranscriptionResponse: ...
    def handle_streaming_transcription_request(...) -> Generator[StreamingTranscriptionEvent]: ...
    def handle_transcription_request(...) -> NonStreamingTranscriptionResponse | Generator[...]: ...
```

Section 3.4.1 でストリーミングを HTTP 400 拒否する方針なので意図的と推測できるが、Protocol 準拠の具体的方針が不明:
- (a) Protocol のサブセットのみ実装し、ルーター側でディスパッチする?
- (b) `handle_streaming_transcription_request()` で例外を投げる?
- (c) 新しい Protocol を定義する?

**推奨**: Section 3.4 に Protocol 準拠の方針を明記する (実装時の判断コストを下げるため)。

## D. 軽微な指摘

- **`config_overrides_path` のデフォルト**: Section 3.3.2 で `Path("config_overrides.json")` (CWD 相対) としているが、Docker コンテナ内では CWD が不定になりうる。XDG 準拠のパスか、専用の `data_dir` 設定との組み合わせを検討してもよい。
- **Section 2.2 の VAD タスク名**: テーブルでは "VAD" と表記されているが、`registry.py:78` では `task="voice-activity-detection"`。表記揺れのみで問題はないが、統一すると読みやすい。
