# Preload / Unload API Design (v2)

Revised from v1 based on design review (`preload-api-design-review.md`).

## Background

STT/TTS models are managed by `SelfDisposingModel` with TTL-based auto-unload.
After TTL expiry, a scenario client needs a way to re-warm the required models
before the session begins, avoiding first-request latency.

For LoRA fine-tuned whisper models (CT2 path), the adapter is merged into base
weights at conversion time, producing a distinct model artifact with its own
`model_id`. No runtime adapter toggle is needed --- the caller simply specifies
the appropriate `model_id` when preloading or making requests.

## New Endpoints

### `POST /v1/models/preload`

Load a model into memory without starting the TTL countdown.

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
must remain tracked. The simplest approach is to let the `model_unloaded_callback`
(`_handle_model_unloaded`) handle removal from `loaded_models`, and remove the
explicit `del` in `unload_model`:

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

| Status | Meaning | `expires_in` |
|--------|---------|--------------|
| `preloaded` | Loaded via preload, no request served yet. Timer not started. | `null` |
| `in_use` | Currently serving a request (`ref_count > 0`). Timer not started. | `null` |
| `expiring` | Idle, TTL countdown active. | `> 0` |
| `idle` | Loaded (e.g. via first request), currently idle, timer not yet started or reset. | `null` |

Decision: adopted Option B from review C-2. `ttl` (static config value) is
renamed to `configured_ttl` to avoid confusion. `expires_in` provides the actual
remaining time (or `null`), allowing talk_room to distinguish "resident, timer
not started" from "counting down." The `status` field (Option A) is also
included for human readability.

## Scenario Usage (talk_room integration)

```
Scenario start
  1. POST /v1/models/preload  {"model_id": "user/whisper-medium-lora-personal", "kind": "stt"}
  2. POST /v1/models/preload  {"model_id": "hexgrad/Kokoro-82M", "kind": "tts"}
  3. ... run scenario ...

Scenario end (cleanup)
  4. POST /v1/models/unload   {"model_id": "user/whisper-medium-lora-personal"}
```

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

- Add `unload_model_by_id()` to `ExecutorRegistry`.
- Add three route handlers in `routers/models.py`.
- Use `ModelId` type for `model_id` parameters in `PreloadRequest` and
  `UnloadRequest` to ensure alias resolution is applied.
- In `BaseModelManager.unload_model()`, do **not** delete from `loaded_models`
  before calling `model.unload()`. Let the unload callback handle removal.
- Compute `status` and `expires_in` from `SelfDisposingModel` internal state
  (`ref_count`, timer state).
- No config changes needed --- this is a runtime API.

## Review Traceability

| Review ID | Category | Resolution |
|-----------|----------|------------|
| C-1 | Bug (impl) | Added implementation invariant to `POST /v1/models/unload`: do not mutate `loaded_models` before `unload()` succeeds. Design contract was already correct. |
| C-2 | Design gap | Adopted Option A+B: renamed `ttl` to `configured_ttl`, added `expires_in` and `status` fields. Updated response example. |
| D-1 | Doc improvement | Added "Cleanup semantics" section distinguishing mandatory vs optional cleanup. |
| D-2 | Doc improvement | Documented `kind` parameter rationale in each endpoint description. |
| D-3 | Design decision | Adopted `ModelId` type for `preload` and `unload` request bodies, consistent with existing model endpoints. |
| Minor | Doc improvement | Updated `/v1/models/loaded` response example to include multiple kinds (stt, tts, vad). |
