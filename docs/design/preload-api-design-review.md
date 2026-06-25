# Preload API Design Review (MDL-2)

Date: 2025-06-25
Target: `docs/design/preload-api-design.md`
Implementation: `190ca9c feat: MDL-2 runtime preload/unload/loaded API endpoints (WIP)`

## Critical Issues

### C-1: `unload_model` の 409 パスで追跡状態が壊れる

**場所**: `base_model_manager.py:157-163`

`BaseModelManager.unload_model()` は `del self.loaded_models[model_id]` を
`model.unload()` の**前**に実行している。`SelfDisposingModel.unload()` は
`ref_count > 0` のとき `ValueError` を投げる (line 84)。

再現シナリオ:

1. モデル A が使用中 (`ref_count > 0`)
2. `POST /v1/models/unload {"model_id": "A"}` が呼ばれる
3. `loaded_models` から A が削除される
4. `model.unload()` が `ValueError` を投げる
5. router が 409 を返す (正しい)
6. しかし `loaded_models` から A は既に消えている (モデルは孤児化)
7. 次に `load_model("A")` が呼ばれると、同じモデルの 2 コピー目がメモリにロードされる

設計書では「409 if the model is still in use」と正しく定義しているが、
実装がこの契約を正しく守れていない。

**修正案**:

```python
def unload_model(self, model_id: str) -> None:
    with self._lock:
        model = self.loaded_models.get(model_id)
        if model is None:
            raise KeyError(f"Model {model_id} not found")
    model.unload()  # ValueError が投げられたら loaded_models はそのまま
    with self._lock:
        self.loaded_models.pop(model_id, None)
```

ただし `model.unload()` 成功時に `model_unloaded_callback` が
`_handle_model_unloaded` 経由で既に `loaded_models` から削除するため、
二重削除にならないよう注意。callback に任せて明示的な `del` を外すのが最もシンプル。

**重要度**: 高 -- メモリ二重ロードにつながる実データ破損

---

### C-2: `GET /v1/models/loaded` の `ttl` フィールドが誤解を招く

**場所**: `registry.py:254`

`sdm.ttl` は**設定された静的 TTL 値** (e.g. 300) であり、残り時間ではない。

| 状態 | 返却値 | 実際 |
|------|--------|------|
| preload 直後 (タイマー未開始) | `ttl: 300` | 無期限常駐 |
| リクエスト処理後 (タイマー進行中) | `ttl: 300` | カウントダウン中 |
| ref_count > 0 (使用中) | `ttl: 300` | タイマー未開始 |

talk_room シナリオでは「モデルがまだ常駐しているか / タイマーが動いているか」
を判断する必要があるが、この値からは区別できない。

**修正案 (いずれか)**:

- A) `status` フィールドを追加: `"preloaded"` / `"in_use"` / `"expiring"` / `"idle"`
- B) `ttl` を `configured_ttl` にリネームし、`expires_in` (タイマー残り秒数 or null) を追加
- C) 最低限、設計書に `ttl` が設定値であることを明記

**重要度**: 高 -- talk_room 統合前に方針決定が必要

---

## Design Improvements

### D-1: "optional cleanup" のスコープが不正確

**場所**: 設計書 line 73-74 (`Scenario end (optional cleanup)`)

preload されたモデルがリクエストを一度も受けなかった場合、
`_decrement_ref` が呼ばれないため TTL タイマーは開始されない。
この場合、**明示的な unload が唯一のメモリ解放手段**となる。

- リクエストが 1 回でも通った場合: TTL で自動解放される -> cleanup は optional
- warm-up のみで使わなかった場合: 自動解放されない -> cleanup は **mandatory**

設計書にこの区別を明記し、シナリオ側の実装指針とすべき。

---

### D-2: `kind` パラメータの非対称性

| Endpoint | `kind` | 理由 |
|----------|--------|------|
| `POST /v1/models/preload` | 必須 (stt/tts) | ローカルモデル検索の対象 executor を限定 |
| `POST /v1/models/unload` | なし | ロード済みモデルから検索 (一意) |
| `GET /v1/models/loaded` | なし | 全種別を返却 |

機能的には合理的だが、設計書に判断理由が書かれていない。
unload は「ロード済みの中から探す」ので kind 不要、という判断を明記すべき。

---

### D-3: Model Alias との整合性

`PreloadRequest.model_id` / `UnloadRequest.model_id` は `str` 型だが、
既存エンドポイント (`get_local_model`, `download`, `delete`) は
`ModelId` 型 (alias 解決あり) を使用している。

CHAT-2 で aliasing が計画されているため、preload/unload で
エイリアスが解決されず 404 になるケースが想定される。
alias 対応の要否を設計段階で決定しておくべき。

---

## Minor

- 設計書の `/v1/models/loaded` レスポンス例は stt のみだが、
  実装は vad / embedding / diarization も返す。ドキュメントを実装に合わせる。

## Summary

| ID | 種別 | 重要度 | 対応タイミング |
|----|------|--------|----------------|
| C-1 | Bug | High | WIP 段階で即修正 |
| C-2 | Design gap | High | talk_room 統合前に方針決定 |
| D-1 | Doc improvement | Medium | 設計書更新時 |
| D-2 | Doc improvement | Low | 設計書更新時 |
| D-3 | Design decision | Medium | CHAT-2 着手前に決定 |
