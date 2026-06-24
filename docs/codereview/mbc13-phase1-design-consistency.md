# MBC-13 Phase 1: 設計一貫性レビュー

**レビュー対象**: MBC-1〜12 の全実装  
**観点**: 設計ドキュメント (v5 要件定義) と実装の齟齬、型定義・命名の一貫性、段階的実装による初期/後期の矛盾  
**日付**: 2026-06-24  

---

## 概要

MBC-1〜12 は v5 要件定義に基づき12タスクで段階的に実装された。全体として設計ドキュメントとの整合性は高く、特に R2 (型定義), R3 (deprecation移行), R4 (ConfigManager) の核心部分は設計通りに実装されている。以下に発見した設計齟齬・一貫性の問題を報告する。

---

## 指摘事項

### DC-1: KokoroCppConfig のデバイスマトリクスが R9 ドキュメントと矛盾 [中]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/config.py:73-76` |
| 関連ドキュメント | `docs/design/model-backend-config5-requirements.md` R9 セクション |

**問題**: R9 ドキュメント (要件定義 L577) では kokoro.cpp のデバイス対応として CUDA/Vulkan/CPU を記載しているが、実装の `KokoroCppConfig` は以下:

```python
class KokoroCppConfig(BaseModel):
    # TTS.cpp currently only supports Metal (macOS) GPU acceleration
    gpu_backend: Literal["auto", "metal", "cpu"] = "auto"
    n_threads: int = 4
```

CUDA/Vulkan ではなく Metal のみ。R11 ドキュメント (L745) でも `gpu_backend: Literal["auto", "cuda", "vulkan", "cpu"]` と記載されており、実装側のコメントには「TTS.cpp currently only supports Metal」とある。

**影響**: MBC-12 (動作検証タスク) で実際のバイナリに合わせて修正された可能性が高いが、設計ドキュメントが更新されていない。

**推奨**: R9/R11 のデバイス対応マトリクスに kokoro.cpp の現状 (Metal のみ) を反映するか、将来 CUDA/Vulkan が追加される場合はその旨を明記する。

---

### DC-2: preload_models のドキュメントと実装の動作不一致 [低]

| 項目 | 内容 |
|------|------|
| ファイル (docstring) | `src/speaches/config.py:200-206` |
| ファイル (実装) | `src/speaches/main.py:108-111` |

**問題**: `Config.preload_models` の docstring には以下の記述がある:

> Application will exit if any model fails to download or is not found in the registry.

しかし `main.py` の `lifespan()` 実装では:

```python
except Exception:
    tracker.fail_download(model_id, "preload failed")
    logger.exception(f"Failed to download model: {model_id}")
    # continue to next model - no exit
```

例外発生時にログを出力して次のモデルに進む。アプリケーションは終了しない。

**影響**: ユーザーが docstring を信頼して preload 失敗を致命的エラーとして扱う運用設計をした場合、期待と異なる動作をする。

**推奨**: docstring を実装に合わせて修正するか、逆に致命的エラーとして `sys.exit(1)` する選択肢もある。どちらの動作が望ましいか決定し、一方に合わせる。

---

### DC-3: ConfigOverrides の merge_into が exclude_none=True の model_dump を使っていない [情報]

| 項目 | 内容 |
|------|------|
| ファイル (設計) | `docs/design/model-backend-config5-requirements.md` R4 セクション L270-275 |
| ファイル (実装) | `src/speaches/config.py:213-219` |

**設計ドキュメント**:
```python
def merge_into(self, base: Config) -> Config:
    updates = self.model_dump(exclude_none=True)
    return base.model_copy(update=updates)
```

**実装**:
```python
def merge_into(self, base: Config) -> Config:
    updates: dict[str, Any] = {}
    if self.tts_backend is not None:
        updates["tts_backend"] = self.tts_backend
    if self.lang_backend is not None:
        updates["lang_backend"] = self.lang_backend
    return base.model_copy(update=updates)
```

**分析**: 実装はフィールドを個別にチェックしており、`model_dump(exclude_none=True)` を使わない。機能的には等価だが、実装の方が型安全性が高い（`model_dump` は `dict[str, Any]` を返すが、個別チェックでは pydantic モデルオブジェクトを直接渡す）。将来 `ConfigOverrides` にフィールドが追加された場合、個別チェック方式では追加漏れのリスクがある一方、`model_dump` 方式は自動対応する。

**推奨**: 現状の実装で問題ないが、フィールド追加時の保守性を考慮すると `model_dump` 方式に統一するか、コメントで意図を明記するとよい。

---

### DC-4: update_overrides が常に全リソースを再構築する [低]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/config_manager.py:80-90` |
| 関連設計 | R4 セクション「変更されたタスクの Executor のみ再構築」 |

**問題**: R4 設計では「変更されたタスクの Executor のみ再構築」と記載されているが、`update_overrides` の実装は:

```python
def update_overrides(self, overrides: ConfigOverrides) -> None:
    with self._lock:
        self._overrides = overrides
        self._effective = overrides.merge_into(self._base_config)
        self._executor_registry.rebuild_tts(self._effective)      # 常に TTS を再構築
        self._completion_client = self._build_completion_client()  # 常に再構築
        old_forwarder = self._api_tts_forwarder
        self._api_tts_forwarder = self._build_api_tts_forwarder()  # 常に再構築
        if old_forwarder is not None:
            old_forwarder.close()
        self._save_overrides()
```

LANG のみ変更する PUT でも `rebuild_tts` が呼ばれ TTS Executor が再構築される。TTS のみ変更する PUT でも `_build_completion_client` が呼ばれる。

**影響**: モデルの再ロード (TTL > 0 で既にロード済みの場合は graceful shutdown → 再構築) が不要なタイミングで発生する可能性がある。頻繁な設定変更がなければ実害は小さい。

**推奨**: `update_overrides` に変更差分の検出ロジックを追加するか、`update_tts_backend` / `update_lang_backend` のような粒度の細かいメソッドを提供する。優先度は低い。

---

### DC-5: lru_cache 移行が部分的に残存 [情報]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/dependencies.py:142, 175` |
| 関連設計 | R4 セクション「@lru_cache の段階的置換」テーブル |

**問題**: R4 設計では `get_speech_client()` と `get_transcription_client()` を ConfigManager 経由に置換すると記載されているが、これら2つは依然 `@lru_cache` のまま:

```python
@lru_cache
def get_speech_client() -> AsyncSpeech:
    ...

@lru_cache
def get_transcription_client() -> AsyncTranscriptions:
    ...
```

**分析**: これらはループバック HTTP クライアント (ASGI Transport 経由で自分自身の TTS/STT エンドポイントを呼ぶ) であり、バックエンド設定変更とは直接関係しない。ループバックのリクエストは speech router を経由するため、router 側で `effective_config` を参照して正しくルーティングされる。したがって機能的な問題はない。

**推奨**: 設計ドキュメントに「speech/transcription のループバッククライアントは lru_cache を維持する（ルーティングは router 側で effective_config を参照するため影響なし）」と明記すると、次のレビュアーが混乱しない。

---

### DC-6: ConfigManager の初期化方式が設計と異なる [低]

| 項目 | 内容 |
|------|------|
| ファイル (設計) | R4 セクション「main.py の ConfigManager 初期化とライフサイクル」 |
| ファイル (実装) | `src/speaches/config_manager.py:126-139`, `src/speaches/main.py:117` |

**設計ドキュメント**:
```python
def create_app() -> FastAPI:
    config = Config()
    config_manager = ConfigManager(config)
    app.state.config_manager = config_manager
```

**実装**: モジュールレベルのシングルトン (`_config_manager`) を使用:
```python
_config_manager: ConfigManager | None = None

def get_config_manager() -> ConfigManager:
    global _config_manager
    if _config_manager is None:
        _config_manager = ConfigManager(Config())
    return _config_manager
```

`create_app()` では `get_config_manager()` を呼び出して `app.state.config_manager` に設定。

**分析**: 設計は `create_app()` 内でのインスタンス化を想定していたが、実装はモジュールレベルシングルトンを採用。テストでは `mocker.patch("speaches.config_manager._config_manager", test_cm)` でパッチしている (`conftest.py:71`)。機能的には問題ないが、テストの分離性に影響がある（グローバル状態のパッチ漏れリスク）。

**推奨**: 現状のアプローチで動作しているため変更不要だが、設計ドキュメントを実装に合わせて更新するとよい。

---

### DC-7: DownloadTracker のシングルトンも同様のパターン [情報]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/download_tracker.py:216-223` |

`DownloadTracker` も `ConfigManager` と同じモジュールレベルシングルトンパターンを採用:
```python
_download_tracker: DownloadTracker | None = None

def get_download_tracker() -> DownloadTracker:
    global _download_tracker
    if _download_tracker is None:
        _download_tracker = DownloadTracker()
    return _download_tracker
```

DC-6 と同様、テスト時のパッチ対象が増える。一貫性の観点では ConfigManager と同じパターンなので問題ないが、`init_download_tracker()` 相当の初期化関数が存在しない点が ConfigManager と異なる。

---

### DC-8: 型定義の一貫性は良好 [合格]

以下の型定義は設計ドキュメントと一致しており、一貫性が保たれている:

| 型 | ファイル | 設計との一致 |
|----|---------|-------------|
| `ApiBackendConfig` | `config.py:17-21` | 一致 |
| `SttBackendConfig` | `config.py:24-38` | 一致 (+ model_validator による明確なエラーメッセージ) |
| `TtsBackendConfig` | `config.py:41-43` | 一致 |
| `LangBackendConfig` | `config.py:46-51` | 一致 |
| `WhisperCppConfig` | `config.py:67-70` | 一致 |
| `ConfigOverrides` | `config.py:209-219` | 一致 (実装方式が異なるが機能等価、DC-3 参照) |
| `TRANSLATION_CAPABLE_ENGINES` | `registry.py:44` | 一致 (`frozenset` で定義) |

---

### DC-9: resolve_lang_api_config の実装は設計に忠実 [合格]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/config.py:222-245` |

`model_fields_set` の親レベル検出方式が正しく実装されている:
```python
lang_explicitly_set = bool(config.lang_backend.model_fields_set - {"backend"})
```

v5 要件定義で最も慎重に議論された箇所であり、v3→v4→v5 の修正履歴を経て正しい実装に到達している。4ケース全てのテストも存在する (`config_test.py:128-186`)。

---

### DC-10: ExecutorRegistry のプロパティ設計は一致 [合格]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/executors/shared/registry.py:47-204` |

R10 設計との一致:
- `_stt_executors` / `_tts_executors` リスト管理: 一致
- `_vad_executor` 単一管理: 一致
- `_wespeaker_speaker_embedding_executor` / `_pyannote_diarization_executor` 個別管理: 一致
- `rebuild_stt` / `rebuild_tts`: 一致
- `translation` の `TRANSLATION_CAPABLE_ENGINES` フィルタ: 一致
- `vad` の単一 Executor 直接返し: 一致
- `all_executors()`: 一致

---

## サマリー

| ID | 重要度 | 概要 | 対応 |
|----|--------|------|------|
| DC-1 | 中 | KokoroCppConfig デバイスマトリクス矛盾 | ドキュメント修正 |
| DC-2 | 低 | preload_models の exit 動作不一致 | docstring or 実装修正 |
| DC-3 | 情報 | merge_into の実装方式差異 | 現状維持可 |
| DC-4 | 低 | update_overrides が全リソース再構築 | 将来的に最適化 |
| DC-5 | 情報 | lru_cache 残存 (機能影響なし) | ドキュメント追記 |
| DC-6 | 低 | ConfigManager 初期化方式の設計差異 | ドキュメント更新 |
| DC-7 | 情報 | DownloadTracker シングルトン一貫性 | 現状維持可 |
| DC-8 | 合格 | 型定義の一貫性 | - |
| DC-9 | 合格 | resolve_lang_api_config | - |
| DC-10 | 合格 | ExecutorRegistry プロパティ | - |

**総合評価**: 設計一貫性は良好。重大な齟齬は発見されなかった。DC-1 のデバイスマトリクス矛盾はドキュメント修正で解決可能。コア設計 (型定義, ConfigManager, ExecutorRegistry, deprecation 移行) は設計ドキュメントに忠実に実装されている。
