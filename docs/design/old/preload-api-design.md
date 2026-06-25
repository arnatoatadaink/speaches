# Preload / Unload API Design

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

- `kind`: `"stt"` | `"tts"` --- determines which executor pool to search.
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

- Searches all executors (stt + tts).
- Returns `200` on success.
- Returns `404` if the model is not currently loaded.
- Returns `409` if the model is still in use (`ref_count > 0`).

### `GET /v1/models/loaded`

List all models currently held in memory.

```json
{
  "models": [
    {
      "model_id": "Systran/faster-whisper-medium",
      "kind": "stt",
      "ref_count": 0,
      "ttl": 300
    }
  ]
}
```

## Scenario Usage (talk_room integration)

```
Scenario start
  1. POST /v1/models/preload  {"model_id": "user/whisper-medium-lora-personal", "kind": "stt"}
  2. POST /v1/models/preload  {"model_id": "hexgrad/Kokoro-82M", "kind": "tts"}
  3. ... run scenario ...

Scenario end (optional cleanup)
  4. POST /v1/models/unload   {"model_id": "user/whisper-medium-lora-personal"}

Articulation practice (no LoRA)
  1. POST /v1/models/preload  {"model_id": "Systran/faster-whisper-medium", "kind": "stt"}
  2. ... run scenario ...
```

## Implementation

- Add `unload_model_by_id()` to `ExecutorRegistry`.
- Add three route handlers in `routers/models.py`.
- No config changes needed --- this is a runtime API.
