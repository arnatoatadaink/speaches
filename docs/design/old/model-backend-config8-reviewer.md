# model-backend-config v8 設計書レビュー

対象: `docs/design/model-backend-config8.md`
レビュー基準: 既存の実装 (HEAD: `c310948` MBC-2 まで完了) との整合性、重複、矛盾、互換性の喪失

---

## 0. 前提の確認

v8 設計書は「ソースコードは fork 元のクリーンな状態」を前提としている (L4)。
つまり v8 は**再実装のリファレンス** (L12) であり、現在の HEAD 状態 (MBC-1/2 実装済み) からの差分ではなく、
upstream のクリーンな状態からの全量仕様書として読むべきドキュメントである。

そのため Section 2 の現行コード記述 (`chat_completion_base_url` / `chat_completion_api_key` など) が
HEAD のコードと一致しないのは矛盾ではなく、意図的に upstream 基準の記述をしている。

---

## 1. 重複: MBC-1/2 で実装済みの内容との対応

以下は Phase 1 のステップと MBC-1/2 の実装状態の対応表。
v8 が「再実装リファレンス」であるため、実装済み内容の再記載は欠陥ではなく、ステータス確認用として整理する。

| Phase 1 ステップ | v8 Section | MBC-1/2 での状態 | コードの一致 |
|-----------------|-----------|-----------------|------------|
| 1. `TaskBackendConfig` 等の型定義追加 | 3.1 | MBC-1 で実装済み (`config.py:24-41`) | 完全一致 |
| 2. `stt/tts/lang_backend` フィールド追加 | 3.2 | MBC-1 で実装済み (`config.py:140-148`) | 完全一致 |
| 3. `nested_model_default_partial_update=True` | 3.2 | **未実装** (`config.py:69` は `env_nested_delimiter` のみ) | **差異あり** |
| 4. `validate_lang_backend` バリデーター | 3.2.2 | MBC-1 で実装済み (`config.py:173-177`) | 完全一致 |
| 5. 旧環境変数の検出バリデーター | 3.2.3 | **未実装** | — |
| 6. 未実装バックエンドの拒否バリデーター | 3.2.4 | **未実装** | — |
| 7. `chat_completion_*` 削除 | 3.2.1 | MBC-2 で実装済み | 完全一致 (grep で残存ゼロ確認) |
| 8. `get_completion_client()` 変更 | 3.2.1 | MBC-2 で実装済み (`dependencies.py:127-134`) | 完全一致 |
| 9. `audio_chat.py` 変更 | 3.2.1 | MBC-2 で実装済み (`audio_chat.py:251-254`) | 完全一致 |
| 10. テストファイル更新 | 3.2.1 | MBC-2 で実装済み | 完全一致 |
| 11. CI 環境変数更新 | 3.2.1 | MBC-2 で実装済み (`test.yaml:49-50`) | 完全一致 |
| 12. `config_overrides.json` 永続化レイヤー | 3.3.2 | **未実装** | — |

**未実装 (Phase 1 残): ステップ 3, 5, 6, 12**

---

## 2. 矛盾: 設計書と実装の不一致

### 2.1 矛盾なし

v8 設計書の **Phase 1 ターゲット仕様** (Section 3.1〜3.2.4) と実装済みコードの間に、
仕様の方向性に関する矛盾は存在しない。実装済み箇所は設計書の記述と完全一致しており、
未実装箇所は Phase 1 の残ステップとして追跡されている。

### 2.2 軽微: 設計書内のコードスニペットの不正確さ

以下は仕様の矛盾ではないが、「再実装リファレンス」として参照する際に誤解を招きうる箇所:

**Section 3.6 の `realtime_ws.py` スニペット (L688-693)**

設計書の記述:
```python
if config.loopback_host_url:
    base_url = f"{config.loopback_host_url}/v1"
else:
    base_url = f"http://{config.host}:{config.port}/v1"
```

実際のコード (`realtime_ws.py:89-93`):
```python
if config.loopback_host_url is not None:
    loopback_base_url = f"{config.loopback_host_url}/v1"
else:
    host = "127.0.0.1" if config.host in ("0.0.0.0", "::") else config.host
    loopback_base_url = f"http://{host}:{config.port}/v1"
```

差異:
- 条件は truthy (`if x`) ではなく `is not None`
- 変数名は `base_url` ではなく `loopback_base_url`
- `else` ブランチに `0.0.0.0` / `::` → `127.0.0.1` の正規化ロジックが存在

設計書のナラティブ (RTC が `loopback_host_url` を無視している問題) は正しい。
スニペットだけが不正確。

### 2.3 軽微: 参照先の消失

L13 で「v7までのドキュメントは破棄済」と宣言しているが、
前提 (L5-11) と Section 7 (L809) は破棄済みファイルを参照している:
- `model-backend-config-decisions.md` (存在しない)
- v1〜v6 の設計書・レビュードキュメント (存在しない)

`ls docs/design/model-backend-config*` で確認:
`config7.md`, `config7-review.md`, `config8.md` のみ存在。
v8 が最終リファレンスであるため実質的な問題はないが、
更新履歴の参照先としては不正確。

---

## 3. 互換性の喪失: 元の実装からの乖離

以下は v8 の設計を全量実装した場合に、fork 元 (upstream) の動作と互換性がなくなる箇所の解説。

### 3.1 [実装済み] `chat_completion_*` フィールドの削除 (Section 3.2.1)

**乖離内容**: upstream の `Config.chat_completion_base_url` / `Config.chat_completion_api_key` を削除し、
`Config.lang_backend.api.base_url` / `Config.lang_backend.api.api_key` に置換。

**影響**:

| 影響対象 | 詳細 |
|---------|------|
| 環境変数 | `CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` → `LANG_BACKEND__API__BASE_URL` / `LANG_BACKEND__API__API_KEY` |
| Python API | `Config(chat_completion_base_url=...)` → `Config(lang_backend=TaskBackendConfig(...))` |
| upstream merge | `config.py`, `dependencies.py`, `audio_chat.py`, `conftest.py`, `realtime_api_test.py`, `test.yaml` の 6 ファイルで毎回コンフリクト |
| 外部コード | `speaches` を Python ライブラリとして import し `Config(chat_completion_base_url=...)` で構築しているコードが壊れる (公開 API ではないため影響限定的) |

**現在の状態**: MBC-2 (`c310948`) で実装済み。旧フィールドは完全に削除されている。

### 3.2 [未実装] 旧環境変数の検出バリデーター (Section 3.2.3)

**乖離内容**: `CHAT_COMPLETION_BASE_URL` / `CHAT_COMPLETION_API_KEY` が `os.environ` に存在する場合、
`ValueError` を送出してアプリの起動を拒否する。

**影響**:
- upstream で正常に動作していた環境変数設定が、fork ではハードエラーになる
- 移行コストは環境変数名の変更のみだが、エラーメッセージを見ずに解決できない
- **エッジケース**: `docker-compose.yaml` の `env_file` や `environment` 経由で注入される変数は
  `os.environ` に反映されるため検出される。一方、アプリ起動前に unset された変数は検出されない

**設計の意図**: Section 2 (互換性レポート) で指摘されたサイレント破壊 (旧変数が無警告で無視される問題) への対策。
意図的な互換性破壊であり、安全方向への変更。

### 3.3 [未実装] 未実装バックエンドの拒否バリデーター (Section 3.2.4)

**乖離内容**: `stt_backend.backend=api` / `tts_backend.backend=api` が設定された場合、
`ValueError` で起動を拒否する。

**影響**:
- MBC-1 の実装では `stt_backend` / `tts_backend` は宣言のみで参照されておらず、
  `STT_BACKEND__BACKEND=api` を設定しても **サイレントに無視** される
- v8 のバリデーターは「無視」を「エラー」に変更する — 振る舞いの変更だが、
  そもそも API バックエンドが動作していない状態をエラーにするのは正しい
- Phase 2 (ステップ 19) で API バックエンド実装と同時にこのバリデーターは削除される
- **Section 3.3.3 との関係**: 設定変更 API が `stt/tts_backend` に `"local"` / `"api"` いずれも許容するのは
  Phase 3 の実装であり、Phase 2 でバリデーターが削除された後になるため矛盾しない

### 3.4 [未実装] `nested_model_default_partial_update=True` (Section 3.2)

**乖離内容**: `Config.model_config` に `nested_model_default_partial_update=True` を追加する。

**影響**:
- **現在 (未実装状態) の問題**: `LANG_BACKEND__API__API_KEY=sk-xxx` のようなリーフ環境変数のみを設定すると、
  `lang_backend.backend` が `"local"` にリセットされ `validate_lang_backend` で起動クラッシュする
- **CI への影響**: `test.yaml` は `LANG_BACKEND__API__BASE_URL` と `LANG_BACKEND__API__API_KEY` のみを設定しているため、
  `speaches_server` fixture のサブプロセスで同じクラッシュが発生する可能性がある
  (ただし `tests/conftest.py` の `DEFAULT_CONFIG` はキーワード引数で明示構築するため影響なし)
- **この設定を追加した場合**: pydantic-settings の全ネストモデルに対してリーフ更新が部分更新として扱われる。
  upstream にはネストモデルが `WhisperConfig` と `OrtOptions` しかないため、
  既存フィールドへの影響は最小限。ただし将来 upstream がネストモデルの動作に依存するコードを追加した場合、
  merge 時に部分更新セマンティクスとの齟齬が生じる可能性がある (低リスク)

### 3.5 [未実装] 実行時設定変更メカニズム (Section 3.3)

**乖離内容**: `config_overrides.json` による実行時オーバーライドレイヤーを追加する。

**影響**:
- 設定解決が「環境変数のみ」から「環境変数 + ファイル」に変更される
- upstream には存在しない概念であり、upstream merge 時にコンフリクトは発生しないが、
  設定の動作が根本的に異なる (upstream は環境変数のみで immutable)
- `config_overrides_path` のデフォルトが CWD 相対 (`Path("config_overrides.json")`) であり、
  Docker コンテナ内では CWD が不定になりうる (設計書でも注意として記載済み)

### 3.6 [未実装] API Handler の追加 (Section 3.4〜3.5)

**乖離内容**: `ApiSttHandler` / `ApiTtsHandler` を追加し、`ExecutorRegistry` に統合する。
ストリーミングと Translation は `backend=api` 時に HTTP 400 で拒否する。

**影響**:
- STT/TTS ルーターの関数シグネチャが変更される (`ConfigDependency` の追加)
- `ExecutorRegistry` に `stt_api_handler` / `tts_api_handler` プロパティが追加される
- ストリーミング対応クライアントが `backend=api` 時に 400 エラーを受ける (ローカルでは成功する機能)
- Translation エンドポイントが `stt_backend=api` 時に使用不可になる
- upstream の `stt.py` / `speech.py` に振り分けロジックが入るため、upstream merge 時に追加のコンフリクトが発生する

---

## 4. 未決定事項の影響度評価

| 未決定事項 | Phase | 影響度 | 備考 |
|-----------|-------|--------|------|
| MBC-15: モデル再ロード方針 (A/B/C) | Phase 3 | 高 | 選択肢 B は API Handler 遷移の明示実装が必須。漏れると `None.handle_*()` でクラッシュ |
| `config_overrides_path` のデフォルトパス | Phase 1 | 中 | Docker 運用で CWD 不定問題 |
| TTS API フォールバックデコード方式 | Phase 2 | 低 | PCM 非サポートプロバイダーのみ影響 |
| `realtime_rtc.py` の `loopback_host_url` | スコープ外 | 低 | 既存コードの不整合、本設計では悪化しない |

---

## 5. 総合評価

v8 設計書は v7 + 互換性レポート (`mbc1-2-compatibility-report.md`) の指摘を正確に反映しており、
既存の MBC-1/2 実装との矛盾は存在しない。

Phase 1 の未実装ステップ (3, 5, 6, 12) は明確に識別可能であり、
特にステップ 3 (`nested_model_default_partial_update=True`) は CI 安定性に直結するため最優先で対応すべき。

互換性の喪失は全て設計書内で明示的にコスト認識されており、意図しない乖離は発見されなかった。
再実装リファレンスとしての完成度は高い。

### 推奨アクション

1. **[即時]** `nested_model_default_partial_update=True` の実装 (Phase 1 ステップ 3) — CI クラッシュの解消
2. **[次回]** 旧環境変数検出バリデーター (ステップ 5) + 未実装バックエンド拒否 (ステップ 6) の実装
3. **[軽微]** Section 3.6 の `realtime_ws.py` スニペットを実コードに合わせて修正
