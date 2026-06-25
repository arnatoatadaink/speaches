# Preload API Design v4 Review (MDL-2)

Date: 2026-06-26
Target: `docs/design/preload-api-design4.md`
Prior: `docs/design/preload-api-design3-review.md` (v3 review)
WIP Impl: `190ca9c feat: MDL-2 runtime preload/unload/loaded API endpoints (WIP)`

---

## v3 Review Traceability

v4 は v3 review の全指摘に対して解決策を明示しており、各指摘をソースコードと
照合して検証した。

| v3 ID | v4 の対応 | 検証結果 |
|-------|-----------|----------|
| C-1 | `kind_map` 廃止、単一パス `list_loaded_models` に再設計 | **Verified** — 下記で詳細確認 |
| C-2 | `preload_model` 失敗時の phantom SDM クリーンアップ追加 | **Verified** — 下記で詳細確認 |
| M-1 | status 判定を `expires_in` property 経由に変更 | **Verified** |
| M-2 | `unload()` の `expire_timer = None` 代入を migration step 1 に明記 | **Verified** |
| M-3 | `preload_model_by_id` 線形探索を future consideration として記録 | **Verified** |

---

## Verified: C-1 (`list_loaded_models` 単一パス再設計)

v3 review C-1 の推奨をそのまま採用しており、以下の保証を確認:

- **`kind_map` 不要**: `kind` はイテレーション元のカテゴリタプルから決定。
  2 パスの間に concurrent modification が起きて `kind` が不整合になるリスクを排除。
- **`list()` スナップショット**: 各 executor の `loaded_models.items()` を `list()` で
  スナップショット。v2 M-3 の `RuntimeError: dictionary changed size during iteration`
  を防止。
- **`"unknown"` フォールバック排除**: v2 M-1 の到達不可コードが設計上不要に。
- **`expires_in` property 経由の status 判定**: v3 M-1 のカプセル化問題を解消。

現行実装（`registry.py:231-257`）に対して、設計の `categorized` リストが
`ExecutorRegistry` の全 executor カテゴリ（STT, TTS, VAD, embedding, diarization）を
網羅していることを確認済み。

---

## Verified (with caveat): C-2 (`preload_model` 失敗時の phantom SDM クリーンアップ)

v4 line 302-312 の try/except パターンを検証:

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

現行実装（`base_model_manager.py:178-181`）と照合した結果、phantom SDM クリーンアップの
基本動作は正確。

**シングルスレッド動作 — Verified**:
1. `load_model()` は `loaded_models` に SDM を追加した後に返す（line 170-176）
2. `preload()` → `_load()` → `load_fn()` が例外を投げた場合、
   `loaded_models.pop()` で SDM を除去して例外を re-raise
3. `load_model()` が既存 SDM を返した場合（2 回目の preload）、
   `preload()` は `model is not None` で即 return するため except には到達しない

**残留問題: `pop` 後の並行リクエストによる SDM 孤立 (新規 Minor)**:

preload 失敗と同一モデルへの並行リクエストが重なった場合:

1. `preload_model("X")` → `load_model` が SDM_A を `loaded_models` に追加して返す
2. `preload()` → `_load()` が `rlock` を保持したまま `load_fn()` で例外（OOM 等）
3. 並行リクエスト → `load_model` は同一 SDM_A を返す（`loaded_models` にある）が
   `rlock` でブロック
4. `_load()` が例外を投げ `rlock` を解放、`except` ブロックが `_lock` を取り
   `loaded_models.pop("X")` → SDM_A が `loaded_models` から除去される
5. 並行リクエストが `rlock` を取得し `_load()` でモデルをロードして SDM_A に保存

結果: SDM_A は生きているモデルを持つが `loaded_models` には存在しない（孤立）。
TTL タイマー発火後のコールバックが `del loaded_models["X"]` を試みるが、その時点で
`"X"` が再登録されていれば別の SDM を誤って除去する可能性がある。

発生条件は「preload 失敗（OOM/ファイル破損）」かつ「同一モデルへの並行リクエスト」
の同時発生であり、実運用での確率は低い。**実装着手をブロックするものではない**が、
C-2 で解決する phantom SDM 問題の副作用として記録する。下記 M-4 を参照。

---

## C-1: `expires_in` property のスレッドセーフティ — TOCTOU race

**場所**: 設計書 line 87-93

```python
@property
def expires_in(self) -> float | None:
    if self._expire_deadline is None:      # read 1
        return None
    remaining = self._expire_deadline - time.monotonic()   # read 2
    return max(remaining, 0)
```

`_expire_deadline` を `rlock` なしで 2 回読み取っている。GIL は各属性アクセスを
アトミックにするが、2 つの `LOAD_ATTR` の間にスレッドスイッチが許される。

**再現シナリオ**:

1. `list_loaded_models()` が `sdm.expires_in` を呼び出す（ロックなし）
2. read 1: `self._expire_deadline` が `1234567.89`（`not None`）→ if を通過
3. 別スレッドで `_increment_ref()` が `self._expire_deadline = None` を設定
4. read 2: `self._expire_deadline` が `None`
5. `None - time.monotonic()` → **`TypeError`** → 500 エラー

`list_loaded_models()` は `loaded_models` のスナップショットを取るが、各 SDM の
プロパティアクセスはロック外で行われるため、talk_room がポーリング中にタイマー
発火やリクエスト開始が重なると現実的に発生し得る。

**修正**: ローカル変数にキャプチャして単一読み取りにする:

```python
@property
def expires_in(self) -> float | None:
    deadline = self._expire_deadline
    if deadline is None:
        return None
    remaining = deadline - time.monotonic()
    return max(remaining, 0)
```

GIL の下では属性の単一読み取りはアトミックであるため、`deadline` への代入時点で
一貫したスナップショットが得られる。`rlock` を取る必要はない。

**重要度**: 中 — 低確率だが `/v1/models/loaded` ポーリング中に 500 エラーとして顕在化。
v2 で `expires_in` が導入されてから全イテレーションで見落とされていた。
migration step 1 で `expires_in` property を追加する際に同時に修正すべき。

---

## Minor

### M-1: `unload_model_by_id` の TOCTOU — `KeyError` が 500 になる

**場所**: `registry.py:224-229`, `models.py:103-114`

```python
# registry.py
def unload_model_by_id(self, model_id: str) -> bool:
    for executor in self.all_executors():
        if model_id in executor.model_manager.loaded_models:  # ロックなしチェック
            executor.model_manager.unload_model(model_id)      # KeyError の可能性
            return True
    return False
```

```python
# models.py
def unload_model(executor_registry, request):
    try:
        found = executor_registry.unload_model_by_id(request.model_id)
    except ValueError as e:         # ValueError のみ捕捉
        raise HTTPException(status_code=409, detail=str(e)) from e
```

`in` チェックと `unload_model()` の間に TTL タイマーが発火し、コールバック経由で
`loaded_models` からモデルが除去されると、`unload_model()` は `KeyError` を raise
する。Router は `ValueError` のみ捕捉するため、`KeyError` は 500 として返る。

v4 で `unload_model()` から明示的 `del` を除去してコールバックに移行した場合、
このウィンドウはさらに拡大する — `unload_model()` の `_lock` 取得とコールバック
による除去の間にモデルが消えるケースが追加される。

**修正案**: Router で `KeyError` も捕捉して 404 にマッピング:

```python
except (ValueError, KeyError) as e:
    status = 409 if isinstance(e, ValueError) else 404
    raise HTTPException(status_code=status, detail=str(e)) from e
```

あるいは `unload_model_by_id` 内で `KeyError` を捕捉して `False` を返す。

**重要度**: 低 — TTL タイマー発火と unload リクエストの同時到着が条件。
ただし v4 で `del` をコールバックに移行する際に合わせて対応すると防御的。

### M-2: `list_loaded_models` のスナップショット間の status 不整合

**場所**: 設計書 line 323-349

`list()` でキーのスナップショットを取った後、各 SDM の `ref_count` と `expires_in`
を個別に読み取るため、読み取り間に状態が変化し得る。例:

1. `ref_count` 読み取り時は `1`（`in_use`）
2. 直後に `_decrement_ref` → `ref_count` が `0` に、タイマー開始
3. `expires_in` 読み取り時は `299.5`

この場合、`ref_count=1` かつ `expires_in=299.5` の不整合なエントリが返る。
ただし status は `ref_count > 0` を先に判定するため `in_use` になり、
`expires_in` の値は無視される。

status endpoint は観測時点のベストエフォートであり、トランザクション保証は
不要。**許容可能**だが、API ドキュメントに「status はポーリング時点の
近似であり、返却値の一貫性は保証されない」旨を記載するとよい。

### M-4: `preload_model` の `pop` による SDM 孤立（C-2 の残留問題）

「Verified (with caveat): C-2」で記述したとおり、preload 失敗と並行リクエストが
重なった場合、`pop` が正常ロード済み SDM を `loaded_models` から除去し、
以降そのモデルが API 経由で管理できなくなる。

**軽減策**: `pop` を実行する前に SDM の状態を確認する:

```python
except Exception:
    with self._lock:
        # モデルが実際にロードされた場合(並行リクエスト経由)は除去しない
        if self.loaded_models.get(model_id) is sdm and sdm.model is None:
            self.loaded_models.pop(model_id, None)
    raise
```

`sdm.model is None` は `rlock` なしで読むが、GIL により単一読み取りはアトミック。
完全な解決は `rlock` も取得するが、デッドリスクになりにくいか検証が必要。
**重要度**: 低 — 発生条件が狭い。将来の `BaseModelManager` リファクタリング時に検討。

---

### M-3（旧 M-3）: `unload_model` の `del` 除去後のコールバック重複呼び出し

**場所**: 設計書 line 148-156

v4 提案の `unload_model`:

```python
def unload_model(self, model_id: str) -> None:
    with self._lock:
        model = self.loaded_models.get(model_id)
        if model is None:
            raise KeyError(f"Model {model_id} not found")
    model.unload()
```

`model.unload()` は内部で `model_unloaded_callback` を呼び、
`_handle_model_unloaded` が `loaded_models` から `model_id` を `del` する。
これは正常動作であり、ロック順序も `rlock` → `_lock` で一貫している。

ただし、`unload()` 内の `model_unloaded_callback` と TTL タイマー経由の
`unload()` が同一 SDM に対して競合する可能性を考慮すると:
- `rlock` が排他制御しているため、`unload()` の 2 重実行は
  `self.model is None` チェックで 2 回目が `ValueError` を raise する
- `_handle_model_unloaded` は `model_id in self.loaded_models` をチェック後に
  `del` するため、2 回目の callback で `model_id` が不在でも安全

**Verified** — コールバック方式に問題はない。

---

## Migration Step の検証

v4 の migration steps 1-6 を現行コードと照合:

| Step | 対象 | 現行コードの状態 | 検証 |
|------|------|------------------|------|
| 1 | `_expire_deadline` + `expires_in` + `expire_timer = None` | `base_model_manager.py:61-91`: フィールド未追加、`unload()` で `cancel()` のみ | **正確** |
| 2 | `preload()` タイマーキャンセル | `base_model_manager.py:93-97`: キャンセルロジックなし | **正確** |
| 3 | `preload_model()` 失敗クリーンアップ | `base_model_manager.py:178-181`: try/except なし | **正確** |
| 4 | `unload_model()` の `del` 除去 | `base_model_manager.py:162`: `del` が `model.unload()` の前 | **正確** |
| 5 | `list_loaded_models()` 単一パス | `registry.py:231-257`: `kind_map` + 2 パス | **正確** |
| 6 | `PreloadRequest`/`UnloadRequest` の `ModelId` 化 | `models.py:76,100`: `model_id: str` | **正確** |

全ステップが現行コードに対して正しいデルタを記述している。
Step 1 に C-1 の `expires_in` ローカル変数修正を含めるべき。

---

## Summary

| ID | 種別 | 重要度 | 概要 |
|----|------|--------|------|
| C-1 | Bug (TOCTOU) | Medium | `expires_in` property が `_expire_deadline` を 2 回読み取り、間にスレッドスイッチで `TypeError` → 500 |
| — | Verified | — | v3 C-1: `list_loaded_models` 単一パス再設計 — v3 review 推奨をそのまま採用、保証を確認 |
| — | Verified | — | v3 C-2: `preload_model` phantom SDM クリーンアップ — try/except パターンは正確 |
| — | Verified | — | v3 M-1: `expires_in` property 経由の status 判定 — カプセル化を維持 |
| — | Verified | — | v3 M-2: `unload()` の `expire_timer = None` — migration step 1 に明記済み |
| M-1 | TOCTOU | Low | `unload_model_by_id` のロックなしチェックと `unload_model` の間で `KeyError` → 500 |
| M-2 | Consistency | Low | `list_loaded_models` の status はベストエフォート（許容可能、ドキュメント推奨） |
| M-3 | Verified | — | `unload_model` のコールバック方式 — ロック順序・二重呼び出し耐性を確認 |
| M-4 | Edge case | Low | `preload_model` の `pop` による SDM 孤立 — preload 失敗と並行リクエストの同時発生時 |

## 総合判定

v4 は v1 から v3 review の全指摘を正しく解決しており、設計として完成度が高い。
`_expire_deadline` のライフサイクル管理、`list_loaded_models` の単一パス再設計、
phantom SDM のクリーンアップはいずれも妥当であり、talk_room 統合に必要な API
contract（preload/unload/loaded）が明確に定義されている。

新たに発見された C-1（`expires_in` の TOCTOU）はローカル変数キャプチャの 1 行で
修正可能であり、migration step 1 に含めるべき。M-1 は防御的に対応すれば
なお良いが、実装着手をブロックするものではない。

**Critical な設計欠陥はなく、C-1 修正を migration step 1 に反映した上で実装着手可能。**
Minor 指摘（M-1, M-4）は実装中に対応するか、将来のリファクタリングで解決することを推奨する。
