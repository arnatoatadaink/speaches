# model-backend-config7 設計書レビュー (MBC-1/MBC-2 互換性)

レビュー対象:
- `docs/design/model-backend-config7.md` (設計書 v7)
- `docs/design/mbc1-2-compatibility-report.md` (互換性レポート)
- MBC-1 (`79772cd`) / MBC-2 (`c310948`) の実装

## レビュー結果サマリ

| ID | 深刻度 | 問題 | ステータス |
|----|--------|------|-----------|
| R-1 | P0 (致命的) | `nested_model_default_partial_update` 未設定 — リーフ環境変数でアプリ起動不可 | **再現確認済み・修正案検証済み** |
| R-2 | P0 (CI破壊) | R-1 の結果として CI の `speaches_server` fixture もクラッシュする | R-1 と同一原因 |
| R-3 | P1 (サイレント破壊) | 旧 `CHAT_COMPLETION_*` 環境変数が無警告で無視される | 設計書に記載なし — 要追加 |
| R-4 | P2 (死コード) | `stt_backend` / `tts_backend` が宣言のみで未参照 | Phase 2 まで想定通りだが注意喚起が必要 |
| R-5 | 情報 | upstream sync コスト (6ファイル毎回コンフリクト) | 設計書 Section 3.2.1 で既知コストとして宣言済み |

---

## R-1: `nested_model_default_partial_update` 未設定 [P0 致命的]

### 再現結果

```bash
$ LANG_BACKEND__API__API_KEY=sk-xxx uv run python -c "from speaches.config import Config; Config()"
# => ValidationError: lang_backend does not support 'local' backend
```

pydantic-settings の入力値に注目:
```
input_value={'lang_backend': {'api': {'api_key': 'sk-xxx'}}}
```

`lang_backend` オブジェクト全体が `{'api': {'api_key': 'sk-xxx'}}` で再構築されるため、
`backend` フィールドが `TaskBackendConfig` のクラスデフォルト (`"local"`) にリセットされる。

### 根本原因

`Config` のフィールドデフォルトと `TaskBackendConfig` のクラスデフォルトが乖離している:

| | `Config` のフィールドデフォルト | `TaskBackendConfig` のクラスデフォルト |
|---|---|---|
| `lang_backend.backend` | `"api"` | `"local"` |
| `stt_backend.backend` | `"local"` | `"local"` |
| `tts_backend.backend` | `"local"` | `"local"` |

`stt_backend` / `tts_backend` はフィールドデフォルトとクラスデフォルトが一致しているため、
`nested_model_default_partial_update=True` を有効にしても既存動作に影響しない。
`lang_backend` のみが乖離しており、これが問題の唯一の引き金。

### 修正案の検証

```bash
$ LANG_BACKEND__API__API_KEY=sk-xxx uv run python -c "
> # nested_model_default_partial_update=True を設定して検証
> c = Config()
> print(f'backend={c.lang_backend.backend}')  # => api (フィールドデフォルト維持)
> print(f'api_key={c.lang_backend.api.api_key.get_secret_value()}')  # => sk-xxx (リーフ更新反映)
> print(f'base_url={c.lang_backend.api.base_url}')  # => http://localhost:11434/v1 (フィールドデフォルト維持)
> "
```

**検証結果: 修正案は有効**。フィールドデフォルトが維持されつつ、リーフのみが正しく更新される。

### 推奨修正

```python
model_config = SettingsConfigDict(
    env_nested_delimiter="__",
    nested_model_default_partial_update=True,
)
```

### 設計書への反映

v7 Section 3.2 の `Config` 定義に `nested_model_default_partial_update=True` を明記すべき。
これは pydantic-settings v2 でネストモデルの環境変数設定を正しく動作させるための必須要件。

---

## R-2: CI 破壊 [P0 — R-1 の帰結]

### メカニズム

1. `.github/workflows/test.yaml` で `LANG_BACKEND__API__BASE_URL` と `LANG_BACKEND__API__API_KEY` を設定
2. `tests/realtime/conftest.py:62` の `multiprocessing.Process` が親の環境変数を継承
3. 子プロセスで `Config()` が構築される際、R-1 と同じ問題で `backend="local"` にリセット
4. `validate_lang_backend` が `ValueError` を送出し、テストサーバーが起動失敗

テストの直接構築 (`tests/conftest.py:30-45`, `tests/realtime_api_test.py`) は
キーワード引数で `lang_backend=TaskBackendConfig(backend="api", ...)` を明示しているため影響なし。
影響を受けるのは `speaches_server` fixture のサブプロセスのみ。

**R-1 の修正で自動的に解消される。**

---

## R-3: 旧環境変数のサイレント無視 [P1]

### 問題

`CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` が環境に残っている場合、
pydantic-settings は未知の環境変数を無視するためエラーも警告も出ない。
ユーザーは LLM API 呼び出し時に初めて (Ollama 接続エラー等で) 気づく。

### 設計書との対比

v7 Section 3.2.1 は upstream sync コストについて記述しているが、
**既存ユーザーの移行パス**については言及していない。

### 推奨

互換性レポートの選択肢 2 (バリデーターでの検出+エラー) を推奨。
実装は `Config` の `model_validator` に追加:

```python
@model_validator(mode="after")
def check_deprecated_env_vars(self) -> Self:
    import os
    deprecated = {
        "CHAT_COMPLETION_BASE_URL": "LANG_BACKEND__API__BASE_URL",
        "CHAT_COMPLETION_API_KEY": "LANG_BACKEND__API__API_KEY",
    }
    found = {old: new for old, new in deprecated.items() if os.environ.get(old)}
    if found:
        mapping = ", ".join(f"{old} -> {new}" for old, new in found.items())
        raise ValueError(
            f"Deprecated environment variables detected: {mapping}. "
            "Please update to the new variable names."
        )
    return self
```

### 設計書への反映

v7 Section 3.2.1 に「旧環境変数の検出」セクションを追加すべき。

---

## R-4: 不活性フィールド (`stt_backend` / `tts_backend`) [P2]

### 状況

Phase 1 (MBC-1) で `Config` に追加されたが、Phase 2 (MBC-10~15) まで
ルーター/Executor からは参照されない。設計書 Section 4 の Phase 構成から
これは想定通りの段階的実装。

### リスク

ユーザーが v7 設計書を読んで `STT_BACKEND__BACKEND=api` を設定しても、
STT は常にローカル Executor を使用し続ける。**エラーは出ない。**

### 推奨

Phase 2 実装前の暫定措置として、`stt_backend` / `tts_backend` に `backend="api"` が
設定された場合に起動時警告を出す:

```python
@model_validator(mode="after")
def warn_unimplemented_backends(self) -> Self:
    import logging
    logger = logging.getLogger(__name__)
    if self.stt_backend.backend == "api":
        logger.warning("stt_backend=api is configured but not yet implemented; STT will use local backend")
    if self.tts_backend.backend == "api":
        logger.warning("tts_backend=api is configured but not yet implemented; TTS will use local backend")
    return self
```

あるいはより安全に、Phase 2 まで `backend="api"` を `ValueError` で拒否する手もある。

---

## R-5: upstream sync コスト [情報]

互換性レポート Section 7 の通り、6ファイルで毎回コンフリクトが発生する。
設計書 Section 3.2.1 で「既知のコスト」として明示的に受容されており、設計判断として妥当。

---

## ロールバックについて

**ロールバック不要**。レビューの対象は MBC-1/MBC-2 の実装そのものであり、
ロールバックするとレビュー対象が消える。設計書の「fork 元のクリーンな状態」は
再実装リファレンスの前提条件であり、レビュー手法の指示ではない。

既に `git diff HEAD~2..HEAD` で差分を確認でき、upstream の状態は
`git diff upstream/master..HEAD` で比較可能。

---

## 推奨アクション (優先順)

1. **[即時] R-1 修正**: `nested_model_default_partial_update=True` を `Config.model_config` に追加
2. **[即時] R-1 検証**: 修正後に `LANG_BACKEND__API__API_KEY=sk-xxx` のみでの起動を確認
3. **[MBC-3 相当] R-3 対応**: 旧環境変数の検出バリデーターを追加
4. **[MBC-3 相当] R-4 対応**: 未実装バックエンドの警告またはバリデーション追加
5. **[文書] 設計書 v7 に R-1, R-3 の要件を追記**
