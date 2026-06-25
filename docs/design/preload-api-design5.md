# Preload / Unload API Design (v5)

Revised from v4 based on design review (`preload-api-design4-review.md`).

## Background

STT/TTS models are managed by `SelfDisposingModel` with TTL-based auto-unload.
After TTL expiry, a scenario client needs a way to re-warm the required models
before the session begins, avoiding first-request latency.

For LoRA fine-tuned whisper models (CT2 path), the adapter is merged into base
weights at conversion time, producing a distinct model artifact with its own
`model_id`. No runtime adapter toggle is needed --- the caller simply specifies
the appropriate `model_id` when preloading or making requests.

## SelfDisposingModel State Changes

v3 requires adding state to `SelfDisposingModel` to support `expires_in`
computation. This was identified as a gap in v2 (review C-1).

### New field: `_expire_deadline`

**Invariant**: `_expire_deadline` is set to `time.monotonic() + ttl` when the
TTL timer starts, and cleared to `None` at **every** timer cancel site.

```python
self._expire_deadline: float | None = None  # monotonic timestamp
```

Cancel sites (all must clear `_expire_deadline`):
- `_increment_ref()` --- request begins, timer cancelled
- `unload()` --- model removed, timer cancelled
- `preload()` --- explicit preload re-invocation, timer cancelled (new in v3)

### Updated methods

```python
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
            self._expire_deadline = None

def unload(self) -> None:
    with self.rlock:
        # ... existing checks ...
        if self.expire_timer:
            self.expire_timer.cancel()
            self.expire_timer = None
            self._expire_deadline = None
        self.model = None
        # ...

def preload(self) -> None:
    with self.rlock:
        if self.model is not None:
            # Cancel running TTL timer (v3 C-2 fix)
            if self.expire_timer:
                self.expire_timer.cancel()
                self.expire_timer = None
                self._expire_deadline = None
            return
        self._load()
```

**Note on `unload()` `expire_timer = None`**: the current implementation
(`base_model_manager.py:85-86`) calls `cancel()` but does not set
`self.expire_timer = None`. While `Timer.cancel()` is idempotent and the SDM
is removed from `loaded_models` after `unload()` succeeds (making stale refs
harmless), `expire_timer` and `_expire_deadline` should be managed as a pair
for consistency. This assignment must be added alongside `_expire_deadline` in
migration step 1.

### New property: `expires_in`

```python
@property
def expires_in(self) -> float | None:
    deadline = self._expire_deadline
    if deadline is None:
        return None
    remaining = deadline - time.monotonic()
    return max(remaining, 0)
```

**TOCTOU fix (v4 review C-1)**: `_expire_deadline` is captured into a local
variable `deadline` before the `None` check. Without this, a thread switch
between the two `LOAD_ATTR` opcodes could allow another thread to set
`_expire_deadline = None` after the `None` check passes but before the
subtraction, resulting in `None - time.monotonic()` → `TypeError` → 500.
Under the GIL, a single attribute read is atomic, so capturing to a local
variable provides a consistent snapshot without requiring `rlock`.

## New Endpoints

### `POST /v1/models/preload`

Load a model into memory without starting the TTL countdown.
If the model is already loaded with an active TTL countdown, the countdown is
cancelled and the model remains resident.

```json
{
  "model_id": "Systran/faster-whisper-medium",
  "kind": "stt"
}
```

- `model_id`: accepts `ModelId` (alias resolution applied, consistent with
  `get_local_model`, `download`, `delete`).
- `kind`: `"stt"` | `"tts"` --- required. Determines which executor pool to
  search. Only STT and TTS executor pools support preloading; VAD, embedding,
  and diarization models are loaded on demand and do not participate in
  preload/unload. This is why `kind` is required here but absent from `unload`
  and `loaded` (see below).
- Returns `200` if the model is now loaded (or was already loaded).
  When the model was already loaded with an active TTL timer, the timer is
  cancelled and the model transitions to `preloaded` status.
- Returns `404` if the model is not found locally.
- The model stays resident until either a request cycle completes (then TTL
  starts) or an explicit unload call.

### `POST /v1/models/unload`

Explicitly remove a model from memory.

```json
{
  "model_id": "Systran/faster-whisper-medium"
}
```

- `model_id`: accepts `ModelId` (alias resolution applied).
- `kind` is not required: the model is looked up from in-memory `loaded_models`
  across all executor pools; a loaded model's identity is already unambiguous
  without specifying its kind.
- Returns `200` on success.
- Returns `404` if the model is not currently loaded.
- Returns `409` if the model is still in use (`ref_count > 0`).

**Implementation invariant**: `loaded_models` must **not** be mutated before
`model.unload()` succeeds. If unload raises (e.g. `ref_count > 0`), the model
must remain tracked. Let the `model_unloaded_callback` (`_handle_model_unloaded`)
handle removal from `loaded_models`, and remove the explicit `del` in
`unload_model`:

```python
def unload_model(self, model_id: str) -> None:
    with self._lock:
        model = self.loaded_models.get(model_id)
        if model is None:
            raise KeyError(f"Model {model_id} not found")
    model.unload()  # raises ValueError if ref_count > 0; loaded_models unchanged
    # callback removes from loaded_models on success
```

### `GET /v1/models/loaded`

List all models currently held in memory, including STT, TTS, VAD, embedding,
and diarization models.

```json
{
  "models": [
    {
      "model_id": "Systran/faster-whisper-medium",
      "kind": "stt",
      "ref_count": 0,
      "status": "preloaded",
      "configured_ttl": 300,
      "expires_in": null
    },
    {
      "model_id": "hexgrad/Kokoro-82M",
      "kind": "tts",
      "ref_count": 1,
      "status": "in_use",
      "configured_ttl": 300,
      "expires_in": null
    },
    {
      "model_id": "silero-vad-v5",
      "kind": "vad",
      "ref_count": 0,
      "status": "expiring",
      "configured_ttl": 300,
      "expires_in": 142.5
    }
  ]
}
```

#### Field definitions

| Field | Type | Description |
|-------|------|-------------|
| `model_id` | `str` | Model identifier |
| `kind` | `str` | `"stt"`, `"tts"`, `"vad"`, `"embedding"`, `"diarization"` |
| `ref_count` | `int` | Number of active references (in-flight requests) |
| `status` | `str` | See status values below |
| `configured_ttl` | `int` | The TTL value from configuration (seconds) |
| `expires_in` | `float \| null` | Seconds until auto-unload, or `null` if timer is not running |

#### Status values

| Status | Meaning | Derivation | `expires_in` |
|--------|---------|------------|--------------|
| `in_use` | Currently serving a request | `ref_count > 0` | `null` |
| `expiring` | Idle, TTL countdown active | `ref_count == 0` and `expires_in is not None` | `> 0` |
| `preloaded` | Loaded, idle, no countdown running | `ref_count == 0` and `expires_in is None` | `null` |

v2 had a fourth status `idle` ("loaded via first request, currently idle, timer
not yet started or reset") but it was indistinguishable from `preloaded` in
internal state --- both have `ref_count == 0` and no timer. Adding a
`_has_been_used` flag would be needed to distinguish them, but the added
complexity provides no value for talk_room's decision-making. The three states
above are directly derivable from existing `SelfDisposingModel` fields (plus
`_expire_deadline`) and cover all talk_room requirements: is the model ready?
is it counting down? is it busy?

**Note on status consistency (v4 review M-2)**: each entry in the response
reflects the observed state at the moment its fields are read. Because
`ref_count` and `expires_in` are read without a per-entry lock, a state
transition (e.g. `_decrement_ref` firing between the two reads) can produce
a logically inconsistent combination such as `ref_count=1, expires_in=299.5`.
In practice, `status` is derived from `ref_count` first, so `in_use` takes
precedence and the `expires_in` value is irrelevant for status. This endpoint
is a best-effort snapshot: callers should treat the returned state as an
approximation of the model's state at the time of the request, not a
transactionally consistent view.

**Note on `ttl <= 0` executors**: pyannote-diarization (`ttl=-1`) never starts
a TTL timer, so its loaded models are always `preloaded` or `in_use` with
`expires_in: null`. wespeaker-speaker-embedding (`ttl=0`) unloads immediately
when `ref_count` drops to zero, so it appears as `in_use` during a request and
is removed from `loaded_models` immediately after.

## Scenario Usage (talk_room integration)

```
Scenario start
  1. POST /v1/models/preload  {"model_id": "user/whisper-medium-lora-personal", "kind": "stt"}
  2. POST /v1/models/preload  {"model_id": "hexgrad/Kokoro-82M", "kind": "tts"}
  3. ... run scenario ...

Scenario end (cleanup)
  4. POST /v1/models/unload   {"model_id": "user/whisper-medium-lora-personal"}
```

### Re-preload between scenarios

When a model is expiring between scenario sessions, a preload call cancels the
TTL countdown:

```
Scenario A ends -> model enters "expiring" (e.g. 300s remaining)
  ... 120s pass ...
Scenario B starts:
  1. POST /v1/models/preload -> timer cancelled, status becomes "preloaded"
  2. ... run scenario B ...
```

Without this (v2 behavior), the timer would continue running and the model
could be unloaded mid-scenario.

### Cleanup semantics

Whether cleanup is required depends on whether a request was served:

| Scenario | TTL timer started? | Cleanup |
|----------|--------------------|---------|
| Preloaded, at least one request served, then idle | Yes | **Optional** --- TTL auto-unload will reclaim memory |
| Preloaded, **no request served** (warm-up only) | No | **Mandatory** --- explicit `POST /v1/models/unload` is the only way to reclaim memory |

Scenario clients should always call unload on session end to guarantee cleanup.
Relying on TTL auto-unload is acceptable only when the client can tolerate the
model remaining resident for the configured TTL duration after last use.

### Example: articulation practice (no LoRA)

```
  1. POST /v1/models/preload  {"model_id": "Systran/faster-whisper-medium", "kind": "stt"}
  2. ... run scenario ...
  3. POST /v1/models/unload   {"model_id": "Systran/faster-whisper-medium"}
```

## Implementation

### SelfDisposingModel changes (core model class)

- Add `_expire_deadline: float | None` field, initialized to `None`.
- Add `expires_in` read-only property with local variable capture to avoid
  TOCTOU race (v4 review C-1; see above).
- Update `_decrement_ref` to set `_expire_deadline` when timer starts.
- Update `_increment_ref` to clear `_expire_deadline` when timer is cancelled.
- Update `unload` to clear `_expire_deadline` and set `expire_timer = None`.
- Update `preload` to cancel running timer and clear `_expire_deadline` when
  called on an already-loaded model.

### BaseModelManager changes

- In `unload_model()`, do **not** delete from `loaded_models` before calling
  `model.unload()`. Remove the explicit `del` and let the unload callback
  handle removal.
- In `preload_model()`, clean up the SDM from `loaded_models` if `_load()`
  fails. When `load_model()` adds an SDM to `loaded_models` and then
  `preload()` → `_load()` → `load_fn()` raises (e.g. OOM, file corruption),
  a phantom SDM with `model=None` is left in `loaded_models`. This causes
  `/v1/models/loaded` to report a false `preloaded` status, and
  `/v1/models/unload` to fail with `409` because `unload()` raises
  `ValueError` on `model is None`.

  ```python
  def preload_model(self, model_id: str) -> SelfDisposingModel[T]:
      sdm = self.load_model(model_id)
      try:
          sdm.preload()
      except Exception:
          with self._lock:
              # Guard: only remove if no concurrent request successfully loaded
              # the model into this SDM while _load() was failing (v4 review M-4)
              if self.loaded_models.get(model_id) is sdm and sdm.model is None:
                  self.loaded_models.pop(model_id, None)
          raise
      return sdm
  ```

  The guard `sdm.model is None` is read without `rlock`, but under the GIL a
  single attribute read is atomic. If a concurrent request acquired `rlock` and
  completed `_load()` between the exception raise and the `except` block, the
  guard prevents removing a live SDM from `loaded_models`. Full correctness
  requires `rlock` as well; that is deferred to a future `BaseModelManager`
  refactoring.

### ExecutorRegistry changes

- Use `ModelId` type for `model_id` parameters in `PreloadRequest` and
  `UnloadRequest` to ensure alias resolution is applied.
- Redesign `list_loaded_models()` as a single-pass implementation that
  eliminates `kind_map` and resolves both concurrent modification (v2 M-3)
  and `"unknown"` fallback (v2 M-1) issues simultaneously:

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

  This approach provides the following guarantees:
  - **No `kind_map`**: `kind` is determined from the iteration source category,
    eliminating the two-pass pattern where `kind_map` could become stale
    between construction and consumption.
  - **Single `list()` snapshot per executor**: each `loaded_models` dict is
    snapshotted once via `list()`, preventing `RuntimeError: dictionary changed
    size during iteration` from concurrent TTL timer unloads.
  - **No `"unknown"` fallback**: since `kind` comes from the categorized tuple,
    it is always a known value. The M-1 issue (unreachable `"unknown"` path)
    is eliminated by design.
  - **`expires_in` property for status**: uses the public `expires_in` property
    instead of accessing `_expire_deadline` directly, maintaining encapsulation.

### Router changes

- Add three route handlers in `routers/models.py` (already present in WIP).
- Change `PreloadRequest.model_id` and `UnloadRequest.model_id` from `str` to
  `ModelId`.
- In the `unload` route handler, catch both `ValueError` (in-use) and
  `KeyError` (TTL timer removed model between the `in` check and `unload_model`
  call) and map them to appropriate HTTP status codes (v4 review M-1):

  ```python
  def unload_model(executor_registry, request):
      try:
          found = executor_registry.unload_model_by_id(request.model_id)
      except ValueError as e:
          raise HTTPException(status_code=409, detail=str(e)) from e
      except KeyError as e:
          raise HTTPException(status_code=404, detail=str(e)) from e
  ```

  Without this, a TTL timer firing between the `model_id in loaded_models`
  check in `unload_model_by_id` and the subsequent `unload_model()` call causes
  an uncaught `KeyError` → 500. This window widens in v4 because the explicit
  `del` is moved to the callback.

### Known limitation

If the same `model_id` exists in multiple executor pools (e.g. registered in
both an STT and TTS executor), `list_loaded_models()` may return duplicate
entries and `unload_model_by_id()` unloads only the first match. This is
unlikely in practice --- no current model spans executor types --- but noted
for future reference.

### Future consideration: `preload_model_by_id` linear search

`preload_model_by_id` uses
`model_id in [model.id for model in executor.model_registry.list_local_models()]`
which constructs a list and performs linear search on every call.
`download_model_by_id` shares the same pattern. Preload frequency is low
enough that this is not a practical concern, but if model counts grow
significantly, a `set` / `dict` based lookup should be considered.

### Future consideration: `preload_model` pop full correctness

The `sdm.model is None` guard in `preload_model()` (migration step 3) uses a
single atomic read under the GIL, which covers the common failure case. Full
correctness against the concurrent-request race requires also acquiring `rlock`
before checking `sdm.model`. This is deferred because the lock ordering
(`_lock` then `rlock`) requires verification against the existing locking
discipline in `BaseModelManager`, and the failure condition (OOM during preload
with simultaneous concurrent request to the same model) is rare in practice.

## Migration from WIP

The WIP implementation (`190ca9c`) is based on v1 and the routing/registry
skeleton is reusable. No rollback is needed. Apply the following forward fixes
in order:

1. Add `_expire_deadline` field and `expires_in` property to `SelfDisposingModel`.
   Use local variable capture in `expires_in` to avoid TOCTOU race (v4 review C-1).
   Also add `self.expire_timer = None` assignment to `unload()` alongside
   `_expire_deadline = None` --- the current implementation calls `cancel()`
   but does not clear the reference, which should be paired for consistency.
2. Add timer cancel logic to `SelfDisposingModel.preload()` (v3 C-2)
3. Add `preload_model()` failure cleanup to `BaseModelManager` --- wrap
   `sdm.preload()` in try/except with `sdm.model is None` guard before pop
   (v4 C-2, v4 review M-4)
4. Remove explicit `del` from `BaseModelManager.unload_model()` (v1 C-1)
5. Redesign `list_loaded_models()` as single-pass implementation --- eliminate
   `kind_map`, use categorized executor list, `list()` snapshot per executor,
   `expires_in` property for status derivation, add `status`/`configured_ttl`/
   `expires_in` fields (v4 C-1, consolidates v2 M-1/M-3 and v3 review M-1)
6. Change `PreloadRequest.model_id` and `UnloadRequest.model_id` to `ModelId`
7. Add `KeyError` → 404 handling in the `unload` route handler (v4 review M-1)

## Review Traceability

### v4 Review (preload-api-design4-review.md)

| Review ID | Category | Resolution in v5 |
|-----------|----------|-------------------|
| C-1 | Bug (TOCTOU in `expires_in`) | `expires_in` property captures `_expire_deadline` to a local variable before `None` check. Added to migration step 1 and documented under the property definition. |
| M-1 | TOCTOU (`unload_model_by_id` KeyError → 500) | Router now catches `KeyError` and maps to 404. Added as migration step 7. |
| M-2 | Status consistency (best-effort) | Added note to `GET /v1/models/loaded` response description: status is a best-effort snapshot, not a transactionally consistent view. |
| M-3 | Verified (callback correctness) | No action required. `unload()` callback approach is correct and safe. |
| M-4 | Edge case (`pop` SDM orphan) | `preload_model()` `pop` now guarded by `sdm.model is None` check. Full `rlock`-based fix deferred to future `BaseModelManager` refactoring. |

### v3 Review (preload-api-design3-review.md)

| Review ID | Category | Resolution in v4 |
|-----------|----------|-------------------|
| C-1 | Design gap (`list_loaded_models` M-3 fix covers 1 of 6 loops) | Redesigned as single-pass: `kind_map` eliminated, `kind` derived from categorized executor list, each executor's `loaded_models` snapshotted once via `list()`. Simultaneously resolves v2 M-1 (`"unknown"` fallback) and v2 M-3 (concurrent modification). |
| C-2 | Bug (`preload_model` failure leaves phantom SDM) | Added try/except cleanup in `BaseModelManager.preload_model()` to remove SDM from `loaded_models` when `_load()` fails. Added as migration step 3. |
| M-1 | Encapsulation (`_expire_deadline` direct access) | Status derivation now uses `expires_in` property instead of `_expire_deadline`. Status-values table updated accordingly. |
| M-2 | Consistency (`unload()` `expire_timer = None`) | Noted in `unload()` code snippet and migration step 1 that `expire_timer = None` must be added alongside `_expire_deadline = None`. |
| M-3 | Performance (`preload_model_by_id` linear search) | Documented as future consideration, out of scope for v4. |

### v2 Review (preload-api-design2-review.md)

| Review ID | Category | Resolution in v3 |
|-----------|----------|-------------------|
| C-1 | Design gap (`expires_in` not computable) | Added "SelfDisposingModel State Changes" section with `_expire_deadline` field, invariant, and all cancel sites. Fixed misleading "No config changes needed" --- core model class changes are required. |
| C-2 | Bug (`preload` does not cancel timer) | `preload()` now cancels running TTL timer and clears `_expire_deadline`. Documented in endpoint behavior ("If the model is already loaded with an active TTL countdown, the countdown is cancelled"). Added "Re-preload between scenarios" section. |
| C-3 | Design gap (`preloaded` vs `idle` indistinguishable) | Adopted Option A: dropped `idle` status. Three states (`in_use`, `expiring`, `preloaded`) are directly derivable from `ref_count` and `_expire_deadline`. |
| M-1 | Code quality (`"unknown"` fallback) | Removed. Eliminated by design in v4 single-pass (kind from iteration source). |
| M-2 | Edge case (cross-executor model_id collision) | Documented as known limitation. |
| M-3 | Bug (concurrent dict modification in `list_loaded_models`) | Resolved by v4 single-pass design --- each executor's dict snapshotted once via `list()`. |
| Impl delta | WIP based on v1 | Added "Migration from WIP" section with ordered forward-fix steps. |

### v1 Review (preload-api-design-review.md)

| Review ID | Resolution |
|-----------|------------|
| C-1 | `unload_model` implementation invariant: do not mutate `loaded_models` before `unload()` succeeds. (Carried from v2, migration step 4.) |
| C-2 | `configured_ttl` + `expires_in` + `status` fields in loaded response. (Carried from v2, now with computable derivation.) |
| D-1 | "Cleanup semantics" section. (Carried from v2.) |
| D-2 | `kind` parameter rationale in endpoint descriptions. (Carried from v2.) |
| D-3 | `ModelId` type for request bodies. (Carried from v2, migration step 6.) |
