# model-backend-config v7 レビューレポート

レビュー日: 2026-06-22
対象: `docs/design/model-backend-config7.md`
比較対象: fork 元ソースコードの現在の状態

## 結論

v7 設計書は既存実装との重大な矛盾や重複なし。軽微な記述精度の問題が 1 件。

---

## 検証結果

### Section 2 (現行コード構造) — 全項目正確

| セクション | 検証内容 | 結果 |
|-----------|---------|------|
| 2.1 Config | `WhisperConfig`, `OrtOptions`, `Config` のフィールド定義 | `config.py:14-146` と一致 |
| 2.2 ExecutorRegistry | 7 つの Executor の名前・エンジン・タスク | `registry.py:33-79` と一致 |
| 2.3 依存関係管理 | `@lru_cache` 関数 5 つの用途と動作 | `dependencies.py:36-200` と一致 |
| 2.4 Handler Protocol | 5 つの Protocol 定義 | `handler_protocol.py:25-117` と一致 |
| 2.5 ルーター | 各ルーターの依存関係注入方式 | `stt.py`, `speech.py`, `chat.py` と一致 |

### Section 3 (設計) — ライン番号・ファイルパス・フィールド名の検証

| 参照 | 設計書の記述 | 実コード | 一致 |
|------|-----------|---------|------|
| `stt.py:59-87` (Translation) | `translate_file()` | L59 `@router.post`, L63 関数定義, L87 return | o |
| `stt.py:124` (Transcription) | `transcribe_file()` 関数定義 | L124 | o |
| `speech.py:86` (TTS) | `synthesize()` 関数定義 | L85 decorator, L86 関数定義 | o |
| `speech.py:93-94` (テキスト前処理) | `strip_emojis()` / `strip_markdown_emphasis()` | L93-94 | o |
| `handler_protocol.py:31-35` | `SpeechRequest` の `text` フィールド | L31-35 | o |
| `dependencies.py:144-200` | ループバッククライアント | `get_speech_client()` L144, `get_transcription_client()` L177 | o |
| `realtime_rtc.py:266-270` | `completion_client` 構築 | L266-270 | o |
| `realtime_ws.py:89-93` | ループバック URL 構築 | L89-93 | **△ (下記参照)** |
| `tests/conftest.py` (1箇所) | `chat_completion_*` の使用 | L37-38 (`DEFAULT_CONFIG` 内) | o |
| `tests/realtime_api_test.py` (7箇所) | `Config(...)` 構築内の `chat_completion_*` | 7 つの `Config()` 呼び出し (L28,46,63,80,100,120,207) | o |
| `tests/realtime/conftest.py` (1箇所コメント) | L61 のコメント | L61 `CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` 言及 | o |
| `.github/workflows/test.yaml` | CI 環境変数 | L49-50 | o |
| `Audio` クラス | `data: NDArray[float32]` + `sample_rate: int` | `audio.py:75-84` | o |

### v6 → v7 差分の正当性

| 変更 | 内容 | 評価 |
|------|------|------|
| レビュー C | `tests/realtime/conftest.py:61` コメント更新を 3.2.1 影響範囲に追加 | 正確。L61 のコメントは確かに `CHAT_COMPLETION_*` を参照しており、影響範囲に含めるべき |
| レビュー A | 3.5.2 に API Handler 遷移テーブル追加 + rebuild メソッドに `config: Config` 引数追加 | 妥当。4 パターン (local→api, api→local, local→local, api→api) を網羅。選択肢 B 使用時の `None` クラッシュリスクの警告も適切 |
| レビュー B | 3.6 に STT/TTS ルーターへの `ConfigDependency` 注入を明示 | 正確。現行コードは `ExecutorRegistryDependency` のみで `ConfigDependency` を持たない。バックエンド振り分けに必要 |
| レビュー E | TTS ルーター擬似コードにテキスト前処理の注記追加 | 正確。`speech.py:93-94` の `strip_emojis` / `strip_markdown_emphasis` は `SpeechRequest` 構築前に適用されており、backend=api 時も適用される旨の注記は実装時の見落とし防止に有効 |

---

## 指摘事項

### A. 軽微: `realtime_ws.py` の引用コードが実装と不正確 (Section 3.6, L581-587)

**設計書の記述**:
```python
if config.loopback_host_url:
    base_url = f"{config.loopback_host_url}/v1"
else:
    base_url = f"http://{config.host}:{config.port}/v1"
```

**実際のコード** (`routers/realtime_ws.py:89-93`):
```python
if config.loopback_host_url is not None:
    loopback_base_url = f"{config.loopback_host_url}/v1"
else:
    host = "127.0.0.1" if config.host in ("0.0.0.0", "::") else config.host
    loopback_base_url = f"http://{host}:{config.port}/v1"
```

**差異**:
1. 変数名が `base_url` ではなく `loopback_base_url`
2. `is not None` チェック vs truthy チェック (動作は同等だが厳密性が異なる)
3. **`0.0.0.0` / `::` → `127.0.0.1` の正規化ロジックが省略されている**

**影響**: 設計書は「再実装のリファレンス」として使用するため、この正規化の省略は再実装時に ws/rtc 間の差異を過小評価するリスクがある。具体的には、rtc 側は `config.host` を直接使用するため `http://0.0.0.0:port/v1` を生成するが、ws 側は `127.0.0.1` に正規化する。設計書の ws 側引用コードが正規化を省略しているため、この差異が目立たなくなっている。

**対応案**: 引用コードを実コードに合わせて更新するか、省略箇所に `# ... (0.0.0.0/:: → 127.0.0.1 正規化あり、簡略化)` のような注記を追加する。

**重要度**: 低。Section 3.6 は当該箇所を「既存コードの不整合であり本設計のスコープ外」と明記しており、設計判断への影響はない。

---

## 確認不要事項

以下は設計として適切であり、追加の検証は不要と判断した:

- `TaskBackendConfig` / `LocalBackendConfig` / `ApiBackendConfig` の型設計は既存の `Config` 構造と矛盾なし
- `lang_backend.backend = "local"` の拒否バリデーションは現行コードに LLM ローカル推論が存在しないことと整合
- `config_overrides.json` の設計は既存の `@lru_cache` パターンへの最小限の侵襲で実現可能
- Protocol 準拠方針 (3 メソッド全実装 + ルーター側 400) は `TranscriptionHandler` の structural typing 特性と整合
- PCM デコード方針は `Audio(data=NDArray[float32], sample_rate=int)` の構造と整合

## 総評

v7 は v6 レビューの 4 指摘 (A, B, C, E) を正確に反映しており、既存コードとの矛盾はない。唯一の軽微な問題は `realtime_ws.py` の引用コードの簡略化であり、設計判断には影響しない。再実装リファレンスとして使用可能な状態。
