# MBC-13 Phase 3: 既存コードとの統合レビュー

**レビュー対象**: ConfigManager 導入による既存パスへの影響、deprecation パスの整合性、lru_cache 移行の完了状況、dependencies.py の整合性  
**観点**: 既存コードとの統合、設定変更の伝播経路、テスト分離性  
**日付**: 2026-06-24  

---

## 概要

MBC-4 (ConfigManager) の導入に伴い、全てのルーターとサブシステムが ConfigManager 経由で設定と Executor を取得する方式に移行された。`dependencies.py` の DI 層は正しく ConfigManager を参照しており、大部分の統合は健全である。以下に発見した統合上の問題を報告する。

Phase 1 の DC-4〜DC-7 と関連する項目については、本レポートでは統合固有の新しい角度からのみ指摘し、重複を避ける。

---

## 指摘事項

### IG-1: init_config_manager() が未使用のデッドコード [中]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/config_manager.py:129-132` |
| 関連 | Phase 1 DC-6 (ConfigManager 初期化方式の設計差異) |

**問題**: `init_config_manager()` は R4 設計に基づき明示的な初期化パスとして定義されたが、プロジェクト全体で一度も呼び出されていない:

```python
def init_config_manager(config: Config, *, overrides_path: Path | None = None) -> ConfigManager:
    global _config_manager
    _config_manager = ConfigManager(config, overrides_path=overrides_path)
    return _config_manager
```

- `main.py:117`: `get_config_manager()` を直接呼び出し (lazy init)
- `tests/conftest.py:71`: `mocker.patch("speaches.config_manager._config_manager", test_cm)` で直接パッチ

`get_config_manager()` が lazy init でシングルトンを生成するため、`init_config_manager()` は設計上の意図 (外部からの明示的初期化) を実現する手段だが、実際には使われていない。

**影響**: コードベースに未使用の公開関数が残り、どちらが正しい初期化パスか曖昧になる。テストでは `init_config_manager` ではなくモジュール変数を直接パッチしているため、`init_config_manager` が壊れていても検出されない。

**推奨**: `init_config_manager()` を削除し、`get_config_manager()` をデフォルト引数付きの唯一の初期化パスとして整理する。または `create_app()` で `init_config_manager()` を呼ぶよう修正して設計通りにする。

---

### IG-2: lru_cache 付き speech/transcription クライアントのテスト分離性問題 [中]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/dependencies.py:142-165, 175-198` |
| 関連 | Phase 1 DC-5 (lru_cache 残存) |

**問題**: `get_speech_client()` と `get_transcription_client()` は `@lru_cache` で装飾されており、テスト間で `cache_clear()` が呼ばれていない:

```python
@lru_cache
def get_speech_client() -> AsyncSpeech:
    config = get_config()  # ConfigManager.effective_config を参照
    ...
```

`conftest.py:71` では `_config_manager` をテスト毎にパッチするが、`lru_cache` は Python プロセスレベルで永続化される。最初のテストで `get_speech_client()` が呼ばれると、以降のテストでは異なる `Config` (`api_key`, `loopback_host_url` 等) を渡しても最初のクライアントが返される。

**分析**: 現在のテストスイートでは `SpeechClientDependency` / `TranscriptionClientDependency` を直接テストするケースが少ないため顕在化していないが、chat completions の voice chat 機能をテストする際に問題が表面化する可能性がある。特に `DEFAULT_CONFIG` の `loopback_host_url=None` では ASGI Transport 経由で `speech_router` / `stt_router` を直接呼ぶため、メインアプリのミドルウェア (CORS, 認証) をバイパスする。

**推奨**: 以下のいずれかで対応:
1. `conftest.py` の `aclient_factory` で `get_speech_client.cache_clear()` / `get_transcription_client.cache_clear()` を呼ぶ
2. Phase 1 DC-5 で議論されたように、これらも ConfigManager の lazy property に移行する

---

### IG-3: Realtime RTC のループバック URL 構築が WS と不整合 [中]

| 項目 | 内容 |
|------|------|
| ファイル (WS) | `src/speaches/routers/realtime_ws.py:89-98` |
| ファイル (RTC) | `src/speaches/routers/realtime_rtc.py:266-270` |

**問題**: WebSocket と WebRTC で completion_client のベース URL 構築ロジックが異なる:

**WebSocket (realtime_ws.py:89-98)**:
```python
if config.loopback_host_url is not None:
    loopback_base_url = f"{config.loopback_host_url}/v1"
else:
    host = "127.0.0.1" if config.host in ("0.0.0.0", "::") else config.host
    loopback_base_url = f"http://{host}:{config.port}/v1"
```

**WebRTC (realtime_rtc.py:266-270)**:
```python
completion_client = AsyncOpenAI(
    base_url=f"http://{config.host}:{config.port}/v1",
    ...
).chat.completions
```

RTC 側は:
- `loopback_host_url` の設定を無視する
- `config.host == "0.0.0.0"` の正規化 (`→ 127.0.0.1`) を行わない

デフォルト設定 (`host="0.0.0.0"`) では `http://0.0.0.0:8000/v1` が生成される。OS によっては `0.0.0.0` への接続が動作するが、移植性が低い。

**起源**: MBC 以前から存在する問題だが、ConfigManager 統合レビューで既存コードの config 消費パターンを調査した結果、発見された。

**推奨**: RTC 側も WS と同じ `loopback_host_url` チェック + `0.0.0.0` 正規化ロジックを使用する。共通ユーティリティ関数に切り出すのが望ましい。

---

### IG-4: テストコードが deprecation 済みフィールドに広く依存 [低]

| 項目 | 内容 |
|------|------|
| ファイル | `tests/conftest.py:38-39`, `tests/realtime_api_test.py:33-34, 51-52, ...` (8箇所) |

**問題**: テストの `Config` 初期化で deprecated な `chat_completion_base_url` / `chat_completion_api_key` を使用している:

```python
# conftest.py:38-39
DEFAULT_CONFIG = Config(
    ...
    chat_completion_base_url="https://api.openai.com/v1",
    chat_completion_api_key=SecretStr(api_key),
    ...
)
```

`realtime_api_test.py` では全てのテストケースで同様のパターンが繰り返されている (8箇所)。

**分析**: `resolve_lang_api_config()` が deprecation フォールバックを正しく処理するため、機能的には問題ない。ただし、将来 `chat_completion_*` フィールドを削除した際にこれらのテストが一斉に壊れる。テストコードが新しい `lang_backend` フィールドを使用していれば、削除時の影響範囲が小さくなる。

**推奨**: テストを `lang_backend` ベースの設定に段階的に移行する:

```python
DEFAULT_CONFIG = Config(
    ...
    lang_backend=LangBackendConfig(
        api=ApiBackendConfig(
            base_url="https://api.openai.com/v1",
            api_key=SecretStr(api_key),
        )
    ),
    ...
)
```

---

### IG-5: UI が起動時の Config スナップショットを保持 [低]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/main.py:219`, `src/speaches/ui/app.py:94-97` |
| ファイル (Settings tab) | `src/speaches/ui/tabs/settings.py:159, 161` |
| ファイル (TTS tab) | `src/speaches/ui/tabs/tts.py:60-61` |

**問題**: `create_app()` で `create_gradio_demo(config)` に渡される `config` は起動時の `base_config` である:

```python
# main.py:219
app = gr.mount_gradio_app(app, create_gradio_demo(config), path="")
```

この `config` は各タブの初期 UI 状態に使用される:
- `tts.py:60`: `config.tts_backend.backend` で初期のモデルコントロール表示/非表示を決定
- `settings.py:159`: `config.tts_backend.backend` でラジオボタンの初期値を決定
- `settings.py:161`: `config.tts_backend.backend` で API 設定セクションの初期表示を決定

Settings タブは `tab.select` イベントで GET `/v1/config` を呼び出して最新の effective_config を反映するため、ユーザーが Settings タブを開けば最新状態に同期される。しかし TTS タブの `model_controls` の初期表示状態は起動時のまま残る可能性がある。

**緩和要因**: Settings タブの `apply_tts` 関数が `tts_model_controls` (TTS タブの Column コンポーネント) を返り値として更新するため、ユーザーが Settings タブで Apply を押した場合は TTS タブも同期される。初回表示のみ起動時スナップショットに依存する。

**推奨**: TTS タブにも `tab.select` イベントで API を呼び出して表示状態を更新するロジックを追加するか、現状の動作をドキュメントに記載する。影響は初回表示のみであり、優先度は低い。

---

### IG-6: Realtime セッションが ConfigManager ではなく独自の completion_client を構築 [情報]

| 項目 | 内容 |
|------|------|
| ファイル (WS) | `src/speaches/routers/realtime_ws.py:94-98` |
| ファイル (RTC) | `src/speaches/routers/realtime_rtc.py:266-270` |
| 対比 | `src/speaches/config_manager.py:92-101` |

**状況**: Realtime の WS/RTC ルーターは、セッション毎に独自の `completion_client` を構築している:

```python
# realtime_ws.py:94-98
completion_client = AsyncOpenAI(
    base_url=loopback_base_url,
    api_key=config.api_key.get_secret_value() if config.api_key else "cant-be-empty",
    max_retries=0,
).chat.completions
```

一方、ConfigManager も `_build_completion_client()` で同様のクライアントを構築するが、こちらは `resolve_lang_api_config()` を使用して直接 LLM API に接続する。Realtime のクライアントはループバック URL を使用してリクエストを自身の `/v1/chat/completions` エンドポイントに送信し、そこから ConfigManager の `completion_client` に転送される。

**分析**: これは意図的な設計であり、Realtime → ループバック HTTP → chat router → ConfigManager.completion_client という多段構成により、設定変更時も chat router が最新の `effective_config` を参照するため、正しく動作する。Realtime のセッション中に lang_backend が変更された場合も、ループバック経由の chat router が新しい `completion_client` を使用する。

**結論**: 統合パスとして健全。

---

### IG-7: dependencies.py の DI 階層が正しく ConfigManager を参照 [合格]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/dependencies.py:33-59, 127-139` |

全ての非キャッシュ DI 関数が ConfigManager シングルトンを経由:

| DI 関数 | 参照パス | 動的更新 |
|---------|---------|---------|
| `get_config()` | `get_config_manager().effective_config` | 反映される |
| `get_executor_registry()` | `get_config_manager().executor_registry` | 反映される |
| `get_config_manager_async()` | `get_config_manager()` | 反映される |
| `get_api_tts_forwarder()` | `get_config_manager().api_tts_forwarder` | 反映される |
| `get_completion_client()` | `get_config_manager().completion_client` | 反映される |

`ConfigManager.update_overrides()` による設定変更後、次のリクエストでは全ての DI が更新済みのインスタンスを返す。speech router の TTS バックエンド分岐 (`config.tts_backend.backend == "api"`) も `effective_config` を参照するため、設定変更が正しく伝播する。

---

### IG-8: deprecation パスが正しく集約されている [合格]

| 項目 | 内容 |
|------|------|
| ファイル (集約点) | `src/speaches/config.py:222-245` |
| ファイル (唯一の呼び出し元) | `src/speaches/config_manager.py:95` |

`chat_completion_base_url` / `chat_completion_api_key` の deprecated フィールドは、`resolve_lang_api_config()` のみで読み取られる。この関数は `ConfigManager._build_completion_client()` からのみ呼び出される。

バイパスパスは存在しない:
- 全ルーターは `CompletionClientDependency` → `get_completion_client()` → `ConfigManager.completion_client` を経由
- Realtime はループバック経由で chat router を通過し、最終的に同じ `ConfigManager.completion_client` に到達

deprecation パスの正しい集約が確認された。

---

### IG-9: TTS バックエンド切替の伝播経路が完全 [合格]

| 項目 | 内容 |
|------|------|
| ファイル (API) | `src/speaches/routers/config.py:20-27` |
| ファイル (ルーティング) | `src/speaches/routers/speech.py:144-154` |
| ファイル (再構築) | `src/speaches/config_manager.py:80-90` |

TTS バックエンド切替の伝播経路:

1. PUT `/v1/config/tts-backend` → `config_manager.update_overrides()`
2. `update_overrides()` 内で:
   - `_effective` を再計算
   - `_executor_registry.rebuild_tts()` で TTS Executor を再構築
   - `_api_tts_forwarder` を再構築
   - 旧 forwarder を `close()`
3. 次の POST `/v1/audio/speech` で:
   - `ConfigDependency` が新しい `effective_config` を返す
   - `config.tts_backend.backend == "api"` で正しいパスにルーティング
   - API パス: `get_api_tts_forwarder()` が新しい forwarder を返す
   - Local パス: `ExecutorRegistryDependency` が再構築済み registry を返す

全段の伝播が確認された。

---

### IG-10: model_aliases の lru_cache は統合上問題なし [合格]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/model_aliases.py:11-13` |

`load_model_id_aliases()` の `@lru_cache` はファイルから JSON を読み込むキャッシュであり、ConfigManager とは無関係。モデルエイリアスは起動時に一度読み込まれれば十分であり、設定変更で変化しない。アプリケーション起動中にファイルが変更された場合の再読み込みは不要 (再起動で対応)。

---

## サマリー

| ID | 重要度 | 概要 | 対応 |
|----|--------|------|------|
| IG-1 | 中 | init_config_manager() が未使用のデッドコード | 削除 or create_app で使用 |
| IG-2 | 中 | lru_cache クライアントのテスト分離性問題 | cache_clear() 追加 or ConfigManager 移行 |
| IG-3 | 中 | Realtime RTC のループバック URL 構築が WS と不整合 | 共通ユーティリティに切り出し |
| IG-4 | 低 | テストが deprecated フィールドに広く依存 | lang_backend ベースに段階的移行 |
| IG-5 | 低 | UI が起動時 Config スナップショットを保持 | tab.select で最新化 or ドキュメント |
| IG-6 | 情報 | Realtime セッションの独自 completion_client | 意図的設計 (ループバック経由で正しい) |
| IG-7 | 合格 | dependencies.py の DI 階層 | - |
| IG-8 | 合格 | deprecation パスの集約 | - |
| IG-9 | 合格 | TTS バックエンド切替の伝播経路 | - |
| IG-10 | 合格 | model_aliases の lru_cache | - |

**総合評価**: ConfigManager 統合は全体として良好に実施されている。`dependencies.py` の DI 層は正しく ConfigManager を参照し、設定変更の伝播経路 (TTS バックエンド切替、LANG バックエンド変更) も完全に機能する。deprecation パス (`chat_completion_*` → `lang_backend.api`) は `resolve_lang_api_config()` に正しく集約されバイパスパスは存在しない。

主要な課題は IG-1 (デッドコード)、IG-2 (テスト分離性)、IG-3 (RTC のループバック不整合) の3点であり、いずれも機能的な不具合ではなく保守性・堅牢性の観点からの改善事項である。
