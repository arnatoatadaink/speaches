# Preload API Design v2 Review (MDL-2)

Date: 2025-06-25
Target: `docs/design/preload-api-design2.md`
Prior: `docs/design/preload-api-design-review.md` (v1 review)
WIP Impl: `190ca9c feat: MDL-2 runtime preload/unload/loaded API endpoints (WIP)`

---

## Critical Issues

### C-1: `expires_in` は現行の `SelfDisposingModel` から算出不可

**場所**: 設計書 line 178-179

> Compute `status` and `expires_in` from `SelfDisposingModel` internal state
> (`ref_count`, timer state).

`threading.Timer` は `.interval`（設定値）を保持するが、**開始時刻や残り時間は公開しない**。
したがって `expires_in`（自動 unload までの残秒数）を計算する手段がない。

```python
# base_model_manager.py:122 — Timer にはタイムスタンプがない
self.expire_timer = threading.Timer(self.ttl, self.unload)
self.expire_timer.start()
```

**必要な変更**: `SelfDisposingModel` にタイマー開始時刻を記録するフィールドを追加する。

```python
# 案: _decrement_ref 内で記録
self._expire_deadline: float | None = None  # monotonic time

def _decrement_ref(self) -> None:
    with self.rlock:
        self.ref_count -= 1
        if self.ref_count <= 0 and self.ttl > 0:
            self._expire_deadline = time.monotonic() + self.ttl
            self.expire_timer = threading.Timer(self.ttl, self.unload)
            self.expire_timer.start()

def _increment_ref(self) -> None:
    with self.rlock:
        self.ref_count += 1
        if self.expire_timer:
            self.expire_timer.cancel()
            self.expire_timer = None
            self._expire_deadline = None  # タイマーキャンセル時にクリア必須

@property
def expires_in(self) -> float | None:
    if self._expire_deadline is None:
        return None
    remaining = self._expire_deadline - time.monotonic()
    return max(remaining, 0)
```

注意: `_expire_deadline` はタイマーをキャンセルするすべての箇所
（`_increment_ref`, `unload`, `preload`）でクリアしないと、
stale な正値が `expires_in` から返却される。

設計書の Implementation セクションは「No config changes needed --- this is a runtime API」とあるが、
`SelfDisposingModel` への状態追加が必要であることが漏れている。
config 変更は不要だが、**コアモデルクラスの変更は必要**。

**重要度**: 高 — `expires_in` が設計の目玉フィールドだが実装方法が未定義

---

### C-2: `preload` が実行中の TTL タイマーをキャンセルしない

**場所**: `base_model_manager.py:93-97`

```python
def preload(self) -> None:
    with self.rlock:
        if self.model is not None:
            return  # 既にロード済み → 何もしない
        self._load()
```

再現シナリオ:

1. シナリオ A 終了 → `_decrement_ref` で TTL タイマー開始（例: 残 300 秒）
2. 120 秒後にシナリオ B 開始 → `POST /v1/models/preload` → 200 返却
3. クライアントはモデルが常駐状態と認識する
4. しかし**タイマーは残り 180 秒で動き続けている**
5. 180 秒後にモデルが自動 unload → シナリオ B の途中でモデル消失

talk_room のユースケースでは「シナリオ間でモデルを warm に保つ」ために preload を再呼び出す
パターンが想定されるが、現在の preload はタイマーをキャンセルしない。

**修正案**:

```python
def preload(self) -> None:
    with self.rlock:
        if self.model is not None:
            if self.expire_timer:
                self.expire_timer.cancel()
                self.expire_timer = None
                self._expire_deadline = None
            return
        self._load()
```

設計書では「Load a model into memory without starting the TTL countdown」と述べているが、
**既に動いているカウントダウンを停止する**動作について未言及。

**重要度**: 高 — talk_room 統合時にシナリオ中のモデル消失として顕在化する

---

### C-3: `preloaded` と `idle` が内部状態から区別不可

**場所**: 設計書 line 124-129

| Status | 条件 | 内部状態 |
|--------|------|----------|
| `preloaded` | preload 経由でロード、リクエスト未処理 | `ref_count == 0`, timer なし |
| `idle` | リクエスト処理後、タイマー未開始 or リセット | `ref_count == 0`, timer なし |

両方とも `ref_count == 0` かつ `expire_timer is None` であり、
「リクエストを処理したことがあるか」を示すフラグが `SelfDisposingModel` にない。

**選択肢**:

- A) `idle` を廃止し `preloaded` に統合する（`status` は human readability 目的なので実用上問題なし）
- B) `SelfDisposingModel` に `_has_been_used: bool` フラグを追加する

`preloaded` / `expiring` / `in_use` の 3 状態で talk_room の判断要件は満たせるため、
A を推奨。

**重要度**: 中 — 実装複雑性に対してリターンが低い

---

## 設計 vs 実装の乖離（v1 レビュー反映状況）

WIP 実装 (`190ca9c`) は v1 設計ベースであり、v2 設計で決定した修正が未適用。
以下は**ロールバック不要、フォワードフィックスで対応可能**。

| v1 Review ID | v2 設計での決定 | WIP 実装の状態 | 対応 |
|---|---|---|---|
| C-1 | `unload_model` で `del` を `model.unload()` の前にしない | `base_model_manager.py:162` で `del` が先 | **未修正** — callback に任せて明示的 `del` を削除する |
| C-2 | `configured_ttl` + `expires_in` + `status` フィールド | `registry.py:254` で `ttl` のみ返却 | **未修正** — loaded response の再設計が必要 |
| D-3 | `ModelId` 型を使用 | `models.py` の `PreloadRequest` / `UnloadRequest` は `model_id: str` | **未修正** — `ModelId` に変更する |

### 推奨

WIP のルーティング層（`preload_model`, `unload_model`, `list_loaded_models` ハンドラ）と
レジストリ層（`preload_model_by_id`, `unload_model_by_id`, `list_loaded_models`）の
構造は v2 でもそのまま使える。ロールバックは不要で、以下を順にフォワードフィックスすればよい:

1. `SelfDisposingModel` に `_expire_deadline` と `_has_been_used`（B 選択時）を追加
2. `preload()` にタイマーキャンセルロジックを追加（C-2）
3. `BaseModelManager.unload_model()` から `del` を削除（v1 C-1）
4. `list_loaded_models()` の返却値を v2 スキーマに更新
5. `PreloadRequest` / `UnloadRequest` の `model_id` を `ModelId` 型に変更

---

## Minor

### M-1: `kind_map` の `"unknown"` フォールバック

`registry.py:252` の `kind_map.get(model_id, "unknown")` は設計書の enum
(`"stt"` / `"tts"` / `"vad"` / `"embedding"` / `"diarization"`) に含まれない。
すべての executor は `all_executors()` でカバーされているため到達しないはずだが、
型安全性のため `"unknown"` を除去するか、到達時に warning を出すべき。

### M-2: cross-executor model_id 衝突

同じ `model_id` が複数の executor に存在した場合（理論上は低確率）:
- `list_loaded_models()` が重複エントリを返す
- `unload_model_by_id()` が最初にマッチした executor のモデルだけを unload する

現時点で実害はないが、将来的に kind ごとの namespace 衝突を考慮する場合は注意。

### M-3: `list_loaded_models` の辞書イテレーション中の concurrent modification

`registry.py:231-257` の `list_loaded_models()` は `loaded_models` を
ロックなしでイテレートしている。TTL タイマーが別スレッドで発火して
`_handle_model_unloaded` → `del self.loaded_models[...]` を実行すると、
`RuntimeError: dictionary changed size during iteration` が発生し 500 エラーになる。

同ファイルの `_graceful_shutdown` (line 163) は `list(...loaded_models.values())` で
スナップショットを取ることでこれを回避している。`list_loaded_models` も同じパターンを適用すべき。

```python
# 修正案
for model_id, sdm in list(executor.model_manager.loaded_models.items()):
    ...
```

---

## Summary

| ID | 種別 | 重要度 | 概要 |
|----|------|--------|------|
| C-1 | Design gap | High | `expires_in` の算出に `SelfDisposingModel` への状態追加が必要 |
| C-2 | Bug (設計) | High | `preload` が既存 TTL タイマーをキャンセルしない |
| C-3 | Design gap | Medium | `preloaded` vs `idle` が内部状態から区別不可 |
| — | Impl delta | — | WIP は v1 ベースであり v2 決定事項が未適用（フォワードフィックスで対応可） |
| M-1 | Code quality | Low | `"unknown"` フォールバックが設計 enum に不在 |
| M-2 | Edge case | Low | cross-executor model_id 衝突時の挙動 |
| M-3 | Bug (impl) | Medium | `list_loaded_models` の辞書イテレーションが concurrent modification で 500 エラー |

### 判定

v2 設計は v1 レビューの指摘を概ね正しく取り込んでいるが、**新たに導入した
`expires_in` / `status` の実現可能性検証が不足**しており（C-1, C-3）、
**preload の再呼び出し時のタイマー競合**（C-2）が talk_room 統合の最大リスク。

WIP 実装はロールバック不要。ルーティング・レジストリの骨格はそのまま活かし、
C-1 → C-2 → v1 未反映分の順でフォワードフィックスを適用することを推奨する。
