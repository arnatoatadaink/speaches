# Preload API Design v3 Review (MDL-2)

Date: 2026-06-25
Target: `docs/design/preload-api-design3.md`
Prior: `docs/design/preload-api-design2-review.md` (v2 review)
WIP Impl: `190ca9c feat: MDL-2 runtime preload/unload/loaded API endpoints (WIP)`

---

## v2 Review Traceability

v3 は v2 review の全指摘に対応を明示しており、トレーサビリティは良好。
各指摘の解決状況を検証した結果を以下にまとめる。

| v2 ID | v3 の対応 | 検証結果 |
|-------|-----------|----------|
| C-1 | `_expire_deadline` フィールド追加、全キャンセルサイトの列挙 | **Verified** — 下記で詳細確認 |
| C-2 | `preload()` にタイマーキャンセルロジック追加 | **Verified** |
| C-3 | `idle` 廃止、3 状態に統合（Option A 採用） | **Verified** |
| M-1 | `"unknown"` フォールバック削除 | **部分的に正しいが M-3 との結合問題あり** — 下記 C-1 |
| M-2 | Known limitation として文書化 | **Verified** |
| M-3 | `list()` スナップショットパターン適用 | **不完全** — 下記 C-1 |
| Impl delta | Migration from WIP セクション追加 | **Verified** — 手順は正確 |

---

## C-1: `list_loaded_models` の M-3 修正が不完全 — kind_map 構築ループが未保護

**場所**: 設計書 line 294-296, 実装 `registry.py:233-245`

v3 は M-3 対応として result 構築ループに `list()` スナップショットを指示している:

```python
for model_id, sdm in list(executor.model_manager.loaded_models.items()):
    ...
```

しかし、現在の `list_loaded_models()` には **6 箇所** の `loaded_models` イテレーションがある:

| 行 | ループ | `list()` 指示 |
|----|--------|---------------|
| 235 | STT kind_map 構築 | **なし** |
| 238 | TTS kind_map 構築 | **なし** |
| 240 | VAD kind_map 構築 | **なし** |
| 242 | embedding kind_map 構築 | **なし** |
| 244 | diarization kind_map 構築 | **なし** |
| 248 | result 構築（`all_executors()` ループ） | **あり** |

kind_map 構築中に TTL タイマーが別スレッドで発火し `_handle_model_unloaded` →
`del self.loaded_models[...]` が実行されると、5 つの未保護ループのいずれかで
`RuntimeError: dictionary changed size during iteration` が発生する。

### M-1 との結合

v3 は M-1 で `kind_map.get(model_id, "unknown")` を除去し、到達不可として
warning ログに変更する方針だが、kind_map ループと result ループの間で concurrent
modification が起きた場合、result ループで見つかった `model_id` が `kind_map` に
存在しない状況が発生し得る。`"unknown"` 除去後はこのケースで `None` または
`KeyError` になる。

### 推奨: kind_map 廃止 + 単一パスへの再設計

```python
def list_loaded_models(self) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    categorized: list[tuple[str, list[Executor[Any, Any]]]] = [
        ("stt", self._stt_executors),
        ("tts", self._tts_executors),
        ("vad", [self._vad_executor]),
        ("embedding", [self._wespeaker_speaker_embedding_executor]),
        ("diarization", [self._pyannote_diarization_executor]),
    ]
    for kind, executors in categorized:
        for executor in executors:
            for model_id, sdm in list(executor.model_manager.loaded_models.items()):
                if sdm.ref_count > 0:
                    status = "in_use"
                elif sdm.expires_in is not None:
                    status = "expiring"
                else:
                    status = "preloaded"
                result.append({
                    "model_id": model_id,
                    "kind": kind,
                    "ref_count": sdm.ref_count,
                    "status": status,
                    "configured_ttl": sdm.ttl,
                    "expires_in": sdm.expires_in,
                })
    return result
```

この方式であれば:
- `kind_map` が不要 — kind はイテレーション元のカテゴリから決定
- 各 executor の `loaded_models` は 1 回だけ `list()` でスナップショット
- M-1 の `"unknown"` 問題と M-3 の concurrent modification 問題が同時に解消

**重要度**: 中 — 高負荷時やタイマー発火タイミング次第で 500 エラーが発生する

---

## Verified: C-1 (`_expire_deadline` キャンセルサイトの網羅性)

v2 review の最重要指摘 C-1 について、v3 の `_expire_deadline` キャンセルサイトが
網羅的であることを確認した。

| パス | `_expire_deadline` 操作 | 正当性 |
|------|-------------------------|--------|
| `_decrement_ref` (ref=0, ttl>0) | **set** (`monotonic() + ttl`) | タイマー開始時に設定 |
| `_increment_ref` (timer cancel) | **clear** (`None`) | リクエスト開始でタイマー取消 |
| `unload` | **clear** (`None`) | モデル除去時にタイマー取消 |
| `preload` (model loaded) | **clear** (`None`) | v3 新規 — 再 preload でタイマー取消 |
| TTL タイマー発火 → `unload()` | **clear** (via `unload`) | 自動 unload 経由で cleared |

全キャンセルパスで `_expire_deadline = None` と `self.expire_timer = None` が
ペアで設定されており、stale な `expires_in` 値が返却されるリスクはない。

---

## Verified: C-2 (`preload` のタイマーキャンセル)

v3 の `preload()` 修正コードは現在の `base_model_manager.py:93-97` に対して正確に
対応しており、talk_room のシナリオ間再 preload ユースケースを正しくカバーする。

---

## C-2: `preload_model` 失敗時にファントム SDM が `loaded_models` に残留

**場所**: `base_model_manager.py:178-181`

```python
def preload_model(self, model_id: str) -> SelfDisposingModel[T]:
    sdm = self.load_model(model_id)  # loaded_models に SDM 追加（model=None）
    sdm.preload()                    # ここで _load() → load_fn() が例外を投げると…
    return sdm
```

`load_model()` は SDM を `loaded_models` に追加した後、`preload()` → `_load()` →
`load_fn()` でモデルをロードする。OOM やファイル破損で `load_fn()` が例外を投げた
場合、`model=None` の SDM が `loaded_models` に残留する。

影響:
1. **`/v1/models/loaded` が偽の `preloaded` を報告** — `ref_count == 0` かつ
   `_expire_deadline is None` なので status は `preloaded` になるが、モデルは
   メモリに存在しない。talk_room が「モデルは ready」と判断してリクエストを送ると
   初回リクエスト時に再ロード試行 → 同じ例外で失敗する。
2. **`/v1/models/unload` で除去不可** — `unload()` は `self.model is None` で
   `ValueError` を raise (`base_model_manager.py:81-82`)。WIP router はこれを
   `409 Conflict` にマッピングするため、クライアントはファントムを API 経由で
   クリーンアップできない。

これは `load_model` の既存問題だが、`/loaded` endpoint の status contract を
前提とする v3 設計で顕在化する。

**修正案**: `preload_model` で `_load()` 失敗時に SDM を `loaded_models` から除去:

```python
def preload_model(self, model_id: str) -> SelfDisposingModel[T]:
    sdm = self.load_model(model_id)
    try:
        sdm.preload()
    except Exception:
        with self._lock:
            self.loaded_models.pop(model_id, None)
        raise
    return sdm
```

**重要度**: 中 — preload はメモリ圧迫時（TTL expiry 後の再ウォームアップ）に
使われるシナリオが多く、OOM 発生確率が相対的に高い

---

## Minor

### M-1: status 判定での `_expire_deadline` 直接参照

設計書 line 305:

```python
elif sdm._expire_deadline is not None:
    status = "expiring"
```

`_expire_deadline` は private フィールドであり、`ExecutorRegistry` から直接参照
するとカプセル化が崩れる。v3 で `expires_in` property を追加しているため、
以下で等価かつカプセル化を維持できる:

```python
elif sdm.expires_in is not None:
    status = "expiring"
```

上記 C-1 の推奨実装ではこのパターンを採用済み。

### M-2: `unload()` の `expire_timer = None` 代入

v3 の `unload()` コードスニペット（line 57-60）:

```python
if self.expire_timer:
    self.expire_timer.cancel()
    self.expire_timer = None
    self._expire_deadline = None
```

現在の実装（`base_model_manager.py:85-86`）は `cancel()` のみで
`self.expire_timer = None` を代入していない:

```python
if self.expire_timer:
    self.expire_timer.cancel()
```

実害は低い — `unload()` 成功後は SDM が `loaded_models` から除去されるため、
`_increment_ref` での再キャンセルは実際には発生しない（`Timer.cancel()` 自体も
冪等で harmless）。ただし `_expire_deadline` との一貫性の観点から、タイマー操作時は
常に `expire_timer` と `_expire_deadline` をペアで管理する方が防御的。
migration ステップ 1 で `_expire_deadline` と同時に適用すべきことを明記するとよい。

### M-3: `preload_model_by_id` の model 検索が O(n)

`registry.py:215` の `model_id in [model.id for model in executor.model_registry.list_local_models()]` は
毎回リストを生成して線形探索する。`download_model_by_id` も同パターン。
preload は頻度が低いため実害はないが、将来的にモデル数が増えた場合は
`set` / `dict` ベースの lookup を検討。v3 のスコープ外だが記録。

---

## Summary

| ID | 種別 | 重要度 | 概要 |
|----|------|--------|------|
| C-1 | Design gap | Medium | `list_loaded_models` の M-3 修正が 6 箇所中 1 箇所のみ。kind_map 廃止 + 単一パスで M-1/M-3 を同時解消する再設計を推奨 |
| C-2 | Design gap | Medium | `preload_model` 失敗時にファントム SDM が `loaded_models` に残留し `/loaded` が偽の `preloaded` を報告 |
| — | Verified | — | v2 C-1: `_expire_deadline` キャンセルサイト網羅性 — 全パス確認済み |
| — | Verified | — | v2 C-2: `preload` タイマーキャンセル — 正確 |
| — | Verified | — | v2 C-3: `idle` 廃止、3 状態統合 — 妥当 |
| M-1 | Encapsulation | Low | status 判定で `_expire_deadline` を直接参照せず `expires_in` property を使用すべき |
| M-2 | Consistency | Low | `unload()` の `expire_timer = None` 代入は `_expire_deadline` との一貫性のため。migration 手順への明記を推奨 |
| M-3 | Performance | Low | `preload_model_by_id` の線形探索（スコープ外） |

## ロールバック判定

ユーザーから WIP 実装（`190ca9c`）のロールバック許容が提示されているが、
**ロールバックは不要**と判断する。

理由:
1. WIP のルーティング層（3 ハンドラ）とレジストリ層（3 メソッド）の骨格は
   v3 設計でもそのまま再利用可能
2. v3 の Migration from WIP セクションの 5 ステップは現行コードに対して正確
3. フォワードフィックスの方がロールバック + 再実装より工数が少ない

v3 設計書に対しては、上記 C-1 の `list_loaded_models` 再設計を反映した上で
migration ステップ 4 を更新し、フォワードフィックスを進めることを推奨する。

## 総合判定

v3 は v2 review の Critical 指摘（C-1, C-2, C-3）をすべて正しく解決しており、
設計の成熟度は高い。`_expire_deadline` のライフサイクル管理は網羅的で、
talk_room 統合のリスクであったタイマー競合問題も解消されている。

残る指摘は `list_loaded_models` の concurrent modification 保護の漏れ（C-1）のみで、
推奨する単一パス再設計で M-1/M-3 と合わせて解消可能。
Critical な設計欠陥はなく、**実装着手可能**。
