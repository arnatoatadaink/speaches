# Preload API Design v5 Review (MDL-2)

Date: 2026-06-26
Target: `docs/design/preload-api-design5.md`
Prior: `docs/design/preload-api-design4-review.md` (v4 review)
WIP Impl: `190ca9c feat: MDL-2 runtime preload/unload/loaded API endpoints (WIP)`

---

## v4 Review Traceability

v5 は v4 review の全指摘に対して解決策を明示しており、各指摘を設計書と
実装コードと照合して検証した。

| v4 ID | v5 の対応 | 検証結果 |
|-------|-----------|----------|
| C-1 | `expires_in` property でローカル変数キャプチャ | **Verified** — 下記で詳細確認 |
| M-1 | Router で `KeyError` を捕捉して 404 にマッピング | **Verified** — 下記で詳細確認 |
| M-2 | API ドキュメントにベストエフォート旨を追記 | **Verified** |
| M-3 | コールバック方式を再確認 — 対応不要 | **Verified (carried forward)** |
| M-4 | `preload_model()` の `pop` に `sdm.model is None` ガード追加 | **Verified** — 下記で詳細確認 |

---

## Verified: C-1 (`expires_in` TOCTOU 修正)

v5 設計書 line 88-94:

```python
@property
def expires_in(self) -> float | None:
    deadline = self._expire_deadline      # 単一読み取り
    if deadline is None:
        return None
    remaining = deadline - time.monotonic()
    return max(remaining, 0)
```

v4 の問題点は「2 つの `LOAD_ATTR` の間にスレッドスイッチが許される」ことだった。
ローカル変数 `deadline` に一度キャプチャすることで GIL 下での単一アトミック読み取りが
保証され、`None - time.monotonic()` → `TypeError` → 500 の経路を排除。

migration step 1 に明記されており、実装漏れは起きにくい。**正確かつ最小限の修正。**

---

## Verified: M-1 (`unload_model_by_id` の `KeyError` → 404)

v5 設計書 line 406-413:

```python
def unload_model(executor_registry, request):
    try:
        found = executor_registry.unload_model_by_id(request.model_id)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
```

現行 WIP (`models.py:103-114`) は `ValueError` のみ捕捉。v4 review M-1 で指摘した
「`in` チェックと `unload_model()` の間に TTL タイマーが発火し `KeyError` → 500」が
防御的に修正されている。migration step 7 への追加も適切。

また、v5 で `unload_model()` の明示的 `del` をコールバックに移行することで
この競合ウィンドウが広がる点にも設計書が言及しており (line 414-416)、
一貫した説明になっている。**正確。**

---

## Verified: M-4 (`preload_model()` の `pop` ガード)

v5 設計書 line 323-336:

```python
def preload_model(self, model_id: str) -> SelfDisposingModel[T]:
    sdm = self.load_model(model_id)
    try:
        sdm.preload()
    except Exception:
        with self._lock:
            if self.loaded_models.get(model_id) is sdm and sdm.model is None:
                self.loaded_models.pop(model_id, None)
        raise
    return sdm
```

v4 の `pop` (ガードなし) に対して、`sdm.model is None` の確認を加えることで
「preload 失敗と並行リクエストが重なった際に正常ロード済み SDM を除去してしまう」
ケースを防いでいる。ガードの GIL 原子性に関する説明 (line 337-343) も正確。

「rlock も取得すれば完全に安全」という点が future consideration として記録されており、
現状の判断として適切。**正確。**

---

## Minor

### M-1: `list_loaded_models()` 内で `expires_in` を 2 回呼び出している

**場所**: 設計書 line 367-369 および line 379

```python
elif sdm.expires_in is not None:   # 1 回目
    status = "expiring"
else:
    status = "preloaded"
result.append({
    ...
    "expires_in": sdm.expires_in,  # 2 回目
})
```

`expires_in` property は毎回 `time.monotonic()` を再計算する。2 回呼び出しの間に
別スレッドが `_increment_ref()` → `_expire_deadline = None` を実行すると、
1 回目は `not None`（`status = "expiring"`）、2 回目は `None` となり、
同一エントリ内で `status="expiring"` かつ `expires_in=null` という矛盾が生じる。

v4 review M-2 で「best-effort snapshot」として許容されているのは `ref_count` と
`expires_in` の **エントリ間** の不整合であり、同一エントリ内での `status`/`expires_in`
の矛盾は別問題。

**修正案**: `expires_in` をローカル変数にキャプチャして status 判定と response の
両方に使う:

```python
expires_in_val = sdm.expires_in
if sdm.ref_count > 0:
    status = "in_use"
elif expires_in_val is not None:
    status = "expiring"
else:
    status = "preloaded"
result.append({
    ...
    "expires_in": expires_in_val,
})
```

これにより、単一エントリの `status` と `expires_in` は同一スナップショットから
派生するため、同一エントリ内の矛盾を排除できる。

**重要度**: 低 — v4 C-1 の修正と同じパターン。実装時に合わせて対応推奨。
実装着手をブロックするものではない。

---

## Note

### M-2: `_decrement_ref` スニペットの省略表示が不明確

**場所**: 設計書 line 38-44

```python
def _decrement_ref(self) -> None:
    with self.rlock:
        self.ref_count -= 1
        if self.ref_count <= 0 and self.ttl > 0:
            self._expire_deadline = time.monotonic() + self.ttl
            self.expire_timer = threading.Timer(self.ttl, self.unload)
            self.expire_timer.start()
```

現行実装 (`base_model_manager.py:115-128`) は 3 分岐を持つ:

```python
if self.ref_count <= 0:
    if self.ttl > 0:           # タイマー起動
        ...
    elif self.ttl == 0:        # 即時アンロード (wespeaker embedding)
        self.unload()
    else:                      # ttl < 0: 無期限常駐 (pyannote diarization)
        ...
```

設計書スニペットは `ttl > 0` 分岐のみを示しており、`ttl == 0` / `ttl < 0` 分岐を
省略している。`unload()` スニペットは `# ...` で省略を明示しているが、
`_decrement_ref` スニペットにはその表示がない。そのままコピーすると `ttl == 0` の
即時アンロードロジックが脱落し、`wespeaker-speaker-embedding` が `ref_count` ゼロ後も
常駐し続けるリグレッションが生じる。

設計書自体が「Note on `ttl <= 0` executors」で `ttl=0/-1` の動作を定義しており、
スニペットの省略と矛盾している。

**修正案**: スニペット末尾に `# ... (ttl == 0 and ttl < 0 branches unchanged)` を追記、
または `migration step 1` の説明に「`ttl == 0` / `ttl < 0` 分岐は変更しない」と
明記する。

**重要度**: 低 — migration step 1 の散文 ("set `_expire_deadline` when timer starts")
は外科的に正確であり、実装着手はブロックしない。ただし実装者がスニペットを
完全な実装として誤解するリスクがある。

---

### N-1: TTL タイマー発火済み後の `preload()` cancel 競合 (既存の動作)

**場所**: `SelfDisposingModel.preload()` と TTL タイマースレッドの間

v5 の変更ではなく既存の動作として記録する。

TTL タイマーが発火し `unload()` スレッドが起動した直後に `preload()` が呼ばれると:

1. タイマースレッドが `unload()` を実行しようとして `rlock` 取得を試みる
2. `preload()` が `rlock` を先に取得し、`expire_timer.cancel()` を呼ぶ
   — しかし cancel は無効（タイマーはすでに起動済み）
3. `preload()` が `rlock` を解放
4. タイマースレッドが `rlock` を取得し `model is not None` / `ref_count == 0` を確認
5. `unload()` が正常に実行され、直前に preload したモデルがアンロードされる

結果: `preload()` 成功直後にモデルがアンロードされる競合。クライアントが
`GET /v1/models/loaded` でポーリングしていれば検知可能。再度 `POST /v1/models/preload`
を呼ぶことで回復できる。

**発生確率**: 極低 (タイマー発火と preload 呼び出しのミリ秒オーダーの競合)。
v5 の設計変更で新たに導入されたものではなく、`threading.Timer.cancel()` の
仕様上の制約に由来する。将来の `SelfDisposingModel` リファクタリングで
「タイマー発火後も `rlock` 内でキャンセルフラグを確認する」パターンを検討できるが、
現時点では許容範囲内。

---

## Migration Step の検証

v5 の migration steps 1-7 を現行コードと照合:

| Step | 対象 | 現行コードの状態 | 検証 |
|------|------|------------------|------|
| 1 | `_expire_deadline` + `expires_in`（ローカル変数キャプチャ）+ `expire_timer = None` | `base_model_manager.py:61-91`: フィールド未追加 | **正確** |
| 2 | `preload()` タイマーキャンセル | `base_model_manager.py:93-97`: キャンセルロジックなし | **正確** |
| 3 | `preload_model()` 失敗クリーンアップ + `sdm.model is None` ガード | `base_model_manager.py:178-181`: try/except なし | **正確** |
| 4 | `unload_model()` の `del` 除去 | `base_model_manager.py:162`: `del` が `unload()` の前 | **正確** |
| 5 | `list_loaded_models()` 単一パス + `status`/`configured_ttl`/`expires_in` フィールド | `registry.py:231-257`: `kind_map` + 2 パス、新フィールドなし | **正確** |
| 6 | `PreloadRequest`/`UnloadRequest` の `model_id` を `ModelId` 化 | `models.py:76,100`: `model_id: str` | **正確** |
| 7 | `unload` router で `KeyError` → 404 | `models.py:107`: `ValueError` のみ捕捉 | **正確** |

全 7 ステップが現行実装に対して正確なデルタを記述している。

---

## Summary

| ID | 種別 | 重要度 | 概要 |
|----|------|--------|------|
| — | Verified | — | v4 C-1: `expires_in` TOCTOU → ローカル変数キャプチャで修正 |
| — | Verified | — | v4 M-1: `KeyError` → 500 → Router で KeyError を 404 にマッピング |
| — | Verified | — | v4 M-2: best-effort snapshot → ドキュメントに明記 |
| — | Verified | — | v4 M-3: コールバック方式の正確性 — 再確認済み |
| — | Verified | — | v4 M-4: `pop` SDM 孤立 → `sdm.model is None` ガードで軽減 |
| M-1 | 改善提案 | 低 | `list_loaded_models()` で `expires_in` を 2 回呼び出し — ローカル変数にキャプチャすると同一エントリ内の矛盾を排除できる |
| M-2 | ドキュメント | 低 | `_decrement_ref` スニペットが `ttl == 0` / `ttl < 0` 分岐を省略マーカーなしで省略 — そのままコピーすると動作リグレッションが生じる |
| N-1 | Note (既存) | — | TTL タイマー発火済み後の `preload()` cancel 競合 — v5 非起因、発生確率極低 |

---

## 総合判定

v5 は v4 review の全指摘を正確に解決しており、設計完成度は高い。

- `expires_in` property の TOCTOU 修正は最小限かつ確実な実装。
- `KeyError` → 404 マッピングは migration step として追加されており漏れにくい。
- `preload_model()` の `sdm.model is None` ガードは v4 M-4 の残留リスクを
  適切なトレードオフで軽減している。
- migration steps 1-7 は全て現行コードに対して正確なデルタを記述。

新たに発見された指摘は M-1 のみであり、これも `sdm.expires_in` をローカル変数に
キャプチャする 1 行の変更で解消できる。実装時に migration step 5 と合わせて対応を
推奨する。

**Critical な設計欠陥はなく、v5 は実装着手可能。**
M-1 は実装時に対応するとなお良い。
