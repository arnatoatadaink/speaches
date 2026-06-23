# MBC-1/MBC-2 互換性レポート

対象コミット:
- `79772cd` feat: add TaskBackendConfig types and backend fields to Config (MBC-1)
- `c310948` refactor: replace chat_completion_* with lang_backend.api (MBC-2)

設計リファレンス: `docs/design/model-backend-config7.md`

## 1. 致命的: ネスト環境変数の部分設定でアプリが起動クラッシュする

### 問題

pydantic-settings v2 の `nested_model_default_partial_update` がデフォルトで `False` のため、
`LANG_BACKEND__API__*` のリーフ環境変数を**1つでも**設定すると、
`TaskBackendConfig` オブジェクト全体がクラスレベルのデフォルトで再構築される。

結果として `lang_backend.backend` が `"api"` (Config フィールドデフォルト) ではなく
`"local"` (TaskBackendConfig クラスデフォルト) にリセットされ、
`validate_lang_backend` バリデーターが `ValueError` を送出してアプリが起動しない。

### 再現手順

```bash
# 旧 CHAT_COMPLETION_API_KEY を新変数名に書き換えただけのケース
LANG_BACKEND__API__API_KEY=sk-xxx python -c "from speaches.config import Config; Config()"
# => ValidationError: lang_backend does not support 'local' backend
```

```bash
# BASE_URL のみ変更した場合も同様
LANG_BACKEND__API__BASE_URL=https://api.openai.com/v1 python -c "from speaches.config import Config; Config()"
# => ValidationError: lang_backend does not support 'local' backend
```

```bash
# voice-chat.md の移行例 (BASE_URL + API_KEY のペア) でも同様にクラッシュ
LANG_BACKEND__API__BASE_URL=https://api.openai.com/v1 \
LANG_BACKEND__API__API_KEY=sk-xxx \
python -c "from speaches.config import Config; Config()"
# => ValidationError: lang_backend does not support 'local' backend
```

### 影響

v7 設計書 Section 3.2 の環境変数マッピング例 (以下) が**そのまま使えない**:

```
LANG_BACKEND__API__BASE_URL=http://localhost:11434/v1
LANG_BACKEND__API__API_KEY=sk-xxx
```

ユーザーは `LANG_BACKEND__BACKEND=api` を**必ず同時に設定**しないとアプリが起動しない。

### 修正案

`SettingsConfigDict` に `nested_model_default_partial_update=True` を追加する:

```python
model_config = SettingsConfigDict(
    env_nested_delimiter="__",
    nested_model_default_partial_update=True,
)
```

実証済み: この設定により、リーフのみ設定した場合でも `Config` フィールドレベルのデフォルト
(`backend="api"`, `base_url="http://localhost:11434/v1"`) が維持される。

### 設計書への反映

v7 Section 3.2 に `nested_model_default_partial_update=True` の必要性を追記すべき。
同様に `STT_BACKEND__*`, `TTS_BACKEND__*` のリーフ設定時も同じ問題が発生しうる。

---

## 2. サイレントな破壊: 旧環境変数が無警告で無視される

### 問題

pydantic-settings の `BaseSettings` は、env var が既知のフィールドにマッピングされない場合、
エラーを出さずに無視する (`extra="forbid"` は pydantic model の init kwargs に対して適用されるが、
環境変数のフィルタリングには適用されない)。

そのため、既存デプロイで `CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` を設定していた
ユーザーのアプリはエラーなく起動するが、**lang_backend はデフォルトの Ollama URL
(`http://localhost:11434/v1`) を使い続ける**。

### 再現手順

```bash
CHAT_COMPLETION_BASE_URL=https://api.openai.com/v1 \
CHAT_COMPLETION_API_KEY=sk-xxx \
python -c "
from speaches.config import Config
c = Config()
print(c.lang_backend.api.base_url)
# => 'http://localhost:11434/v1'  (旧設定が無視されている)
"
```

### 影響

| 旧設定 | 新状態 | 症状 |
|--------|--------|------|
| `CHAT_COMPLETION_BASE_URL=https://api.openai.com/v1` | 無視 | LLM リクエストがデフォルトの Ollama に飛び、接続エラーまたは誤った応答 |
| `CHAT_COMPLETION_API_KEY=sk-xxx` | 無視 | 認証が `cant-be-empty` (デフォルト) のまま |

実際のエラーは LLM API 呼び出し時に初めて発生するため、原因の特定が困難。

### 設計書との対比

v7 Section 3.2.1 は「upstream sync 時にコンフリクトが発生する」コストについて記述しているが、
**既存ユーザーの環境変数が無警告で無視される**サイレント破壊については言及していない。

### 緩和策の選択肢

1. **起動時警告ログ**: `CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` が環境に残っている場合、
   `logger.warning()` で非推奨メッセージを出力する
2. **バリデーター**: 旧環境変数の存在を検出してエラーにし、マイグレーション手順を提示する
3. **後方互換エイリアス**: `CHAT_COMPLETION_BASE_URL` を `LANG_BACKEND__API__BASE_URL` のフォールバックとして読む

選択肢 2 が最も安全 (サイレントな誤動作を防ぐ)。

---

## 3. 不活性なフィールド: stt_backend / tts_backend は宣言のみ

### 現状

`stt_backend` と `tts_backend` は `Config` に追加済みだが、以下のどこからも参照されていない:

- `src/speaches/routers/stt.py`
- `src/speaches/routers/speech.py`
- `src/speaches/executors/`
- `src/speaches/dependencies.py`

```bash
$ grep -rn "stt_backend\|tts_backend" src/speaches/routers/ src/speaches/executors/ src/speaches/dependencies.py
# (出力なし)
```

### 影響

- `STT_BACKEND__BACKEND=api` / `TTS_BACKEND__BACKEND=api` を設定してもルーターの振る舞いは変わらない
- ユーザーが API バックエンドを設定しても、STT/TTS は常にローカル Executor を使用し続ける
- Phase 2 (MBC-10〜15) まで実効性のないフィールドが存在する

### リスク

- ユーザーが設定したと思い込んで API バックエンドが動作していないことに気づかない
  (特に、v7 設計書を読んで設定を行うユーザーにとって)

---

## 4. プログラム的な Config 構築の破壊

### 問題

`Config(chat_completion_base_url=..., chat_completion_api_key=...)` で Config を直接構築していた
コードが壊れる。

### 影響範囲 (MBC-2 で修正済み)

| ファイル | 箇所数 | 状態 |
|---------|-------|------|
| `tests/conftest.py` | 1 | 修正済み |
| `tests/realtime_api_test.py` | 7 | 修正済み |
| `src/speaches/dependencies.py` | 1 | 修正済み |
| `src/speaches/ui/tabs/audio_chat.py` | 1 | 修正済み |

全箇所が MBC-2 コミットで `lang_backend=TaskBackendConfig(...)` 形式に更新されている。

### 残存リスク

外部から `speaches` を Python ライブラリとして import し、
`Config(chat_completion_base_url=...)` を呼んでいるコードが存在する場合は壊れる
(pydantic の `extra="forbid"` によりバリデーションエラー)。
ただしこれは公開 API ではないため影響は限定的。

---

## 5. CI が現在壊れている可能性が高い

`.github/workflows/test.yaml` の環境変数は MBC-2 で更新済み:

| 旧 | 新 |
|----|-----|
| `CHAT_COMPLETION_BASE_URL` | `LANG_BACKEND__API__BASE_URL` |
| `CHAT_COMPLETION_API_KEY` | `LANG_BACKEND__API__API_KEY` |

しかし Section 1 の `nested_model_default_partial_update` 問題により、
この2つのリーフ環境変数だけでは `lang_backend.backend` が `"local"` にリセットされ起動クラッシュする。

CI の実行パス:
1. `pytest -m "not requires_openai"` が `tests/realtime/` のテストを含む (マーカーなし)
2. `tests/realtime/conftest.py` の `speaches_server` fixture がサブプロセスで uvicorn を起動
3. サブプロセスは親の環境変数を継承し、`Config()` を構築
4. `LANG_BACKEND__API__BASE_URL` + `LANG_BACKEND__API__API_KEY` のみ → `backend="local"` → バリデーションエラー

**実証**: 同じ環境変数ペアで `Config()` 構築を試行し、クラッシュを確認済み:
```bash
LANG_BACKEND__API__BASE_URL=https://api.openai.com/v1 \
LANG_BACKEND__API__API_KEY=sk-xxx \
python -c "from speaches.config import Config; Config()"
# => ValidationError: lang_backend does not support 'local' backend
```

なお、`tests/conftest.py` の `DEFAULT_CONFIG` や `tests/realtime_api_test.py` の Config 構築は
キーワード引数で明示的に `lang_backend=TaskBackendConfig(backend="api", ...)` を渡しているため、
環境変数の部分更新問題の影響を受けない。`speaches_server` fixture のサブプロセスのみが影響を受ける。

---

## 6. ドキュメントの更新状態

| ファイル | 状態 | 備考 |
|---------|------|------|
| `docs/usage/voice-chat.md` | 更新済み | 環境変数名を新形式に変更 |
| `docs/openapi.json` | 影響なし | `chat_completion` 参照は OpenAI スキーマ名で config フィールドとは無関係 |
| `Dockerfile` | 影響なし | 環境変数の記述なし |
| `compose.yaml` | 影響なし | `.env` ファイル読み込みのみ、変数名の記述なし |

---

## 7. upstream との sync コスト

v7 Section 3.2.1 で「既知のコスト」として宣言済み。

| 差分ポイント | upstream | fork (MBC-1/2後) | merge 時の影響 |
|-------------|----------|-------------------|---------------|
| `config.py`: `chat_completion_*` フィールド | 存在する | 削除済み、`*_backend` に置換 | 毎回コンフリクト |
| `dependencies.py`: `get_completion_client()` | `config.chat_completion_*` 参照 | `config.lang_backend.api.*` 参照 | コンフリクト |
| `ui/tabs/audio_chat.py` | `config.chat_completion_*` 参照 | `config.lang_backend.api.*` 参照 | コンフリクト |
| `tests/conftest.py` | `Config(chat_completion_*=...)` | `Config(lang_backend=...)` | コンフリクト |
| `tests/realtime_api_test.py` | `Config(chat_completion_*=...)` | `Config(lang_backend=...)` | コンフリクト |
| `.github/workflows/test.yaml` | `CHAT_COMPLETION_*` | `LANG_BACKEND__*` | コンフリクト |

upstream が `chat_completion_*` フィールドを変更するたびに、merge 時に6ファイルでコンフリクトが発生する。

---

## 8. 設計書 v7 との差異サマリ

| v7 設計書の記述 | MBC-1/2 の実装 | 差異 |
|----------------|---------------|------|
| Section 3.2: Config に `stt_backend`, `tts_backend`, `lang_backend` 追加 | 実装済み | なし |
| Section 3.2: 環境変数マッピング例 | 動作しない (Section 1 参照) | **差異あり — nested_model_default_partial_update 未設定** |
| Section 3.2.1: `chat_completion_*` 削除 | 実装済み | なし |
| Section 3.2.1: CI 環境変数変更 | 実装済み | Section 1 の問題により CI でも起動失敗の可能性 |
| Section 3.2.2: `lang_backend.backend="local"` バリデーション | 実装済み | なし |
| Section 3.1: `TaskBackendConfig`, `LocalBackendConfig`, `ApiBackendConfig` 型定義 | 実装済み | なし |

---

## 9. 推奨アクション (優先順)

1. **[P0] `nested_model_default_partial_update=True` を追加** — Section 1 の起動クラッシュを解消
2. **[P0] CI で起動テストを実行して修正を検証** — `LANG_BACKEND__API__*` のみの設定で起動することを確認
3. **[P1] 旧環境変数の検出ログまたはバリデーター追加** — Section 2 のサイレント破壊を防止
4. **[P2] 設計書 v7 に `nested_model_default_partial_update` の要件を追記**
