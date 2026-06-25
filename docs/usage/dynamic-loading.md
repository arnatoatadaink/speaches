`speaches` loads models lazily on first request and automatically unloads them after a configurable idle period (TTL). The preload/unload/loaded APIs give you explicit control over which models are in memory.

## How Dynamic Loading Works

When a request arrives for a model that is not yet in memory, `speaches` loads it before processing and returns the result. After the request completes, an idle countdown (TTL) starts. If no new requests arrive within the TTL, the model is unloaded from memory to free resources.

| TTL value | Behavior |
|-----------|----------|
| `> 0` (default: `300`) | Unload after that many seconds of idle time |
| `0` | Unload immediately after each request |
| `-1` | Never unload (keep loaded indefinitely) |

TTL is configured per model type:

```bash
STT_MODEL_TTL=300     # seconds (default)
TTS_MODEL_TTL=300     # seconds (default)
VAD_MODEL_TTL=-1      # never unload (default)
```

## Listing Loaded Models

To see which models are currently in memory:

```bash
curl "$SPEACHES_BASE_URL/v1/models/loaded"
```

Example response:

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
      "model_id": "speaches-ai/Kokoro-82M-v1.0-ONNX",
      "kind": "tts",
      "ref_count": 1,
      "status": "in_use",
      "configured_ttl": 300,
      "expires_in": null
    }
  ]
}
```

### Model Status

| Status | Description |
|--------|-------------|
| `preloaded` | Loaded in memory, TTL timer is not running. Stays loaded until a request triggers TTL or it is explicitly unloaded. |
| `in_use` | Currently handling one or more requests (`ref_count > 0`). Cannot be unloaded. |
| `expiring` | Idle countdown is active. `expires_in` shows the remaining seconds before automatic unload. |

The `expires_in` field is `null` when the model is `preloaded` or `in_use`, and a non-negative float when `expiring`.

## Preloading a Model

Preloading loads a model into memory immediately, without waiting for a request. It also cancels any pending TTL countdown on an already-loaded model, keeping it loaded indefinitely until the next request or an explicit unload.

!!! note

    The model must be downloaded before it can be preloaded. Use `POST /v1/models/{model_id}` or the startup `STT_MODEL_PRELOAD` / `TTS_MODEL_PRELOAD` environment variables to download it first.

```bash
curl "$SPEACHES_BASE_URL/v1/models/preload" \
  -X POST \
  -H "Content-Type: application/json" \
  -d '{"model_id": "Systran/faster-whisper-medium", "kind": "stt"}'
```

The `kind` field is required and must be either `"stt"` or `"tts"`. It routes the request to the correct executor.

**Response (200 OK):**

```json
{"detail": "Model 'Systran/faster-whisper-medium' preloaded as stt"}
```

**Error responses:**

| Code | Reason |
|------|--------|
| `404` | Model not found locally. Download it first. |
| `500` | Model failed to load (e.g., corrupted files). |

## Unloading a Model

To free memory immediately without waiting for the TTL:

```bash
curl "$SPEACHES_BASE_URL/v1/models/unload" \
  -X POST \
  -H "Content-Type: application/json" \
  -d '{"model_id": "Systran/faster-whisper-medium"}'
```

**Response (200 OK):**

```json
{"detail": "Model 'Systran/faster-whisper-medium' unloaded"}
```

**Error responses:**

| Code | Reason |
|------|--------|
| `404` | Model is not currently loaded. |
| `409` | Model is in use (`ref_count > 0`). Wait for requests to complete. |

## Common Patterns

### Warm up before a session

Download and preload a model before starting a time-sensitive session so the first request has no load latency:

```bash
# Download (if not already present)
curl "$SPEACHES_BASE_URL/v1/models/Systran/faster-whisper-medium" -X POST

# Preload into memory
curl "$SPEACHES_BASE_URL/v1/models/preload" \
  -X POST \
  -H "Content-Type: application/json" \
  -d '{"model_id": "Systran/faster-whisper-medium", "kind": "stt"}'
```

### Check load status

```bash
curl "$SPEACHES_BASE_URL/v1/models/loaded" | jq '.models[] | {model_id, status, expires_in}'
```

### Free memory between scenarios

```bash
curl "$SPEACHES_BASE_URL/v1/models/unload" \
  -X POST \
  -H "Content-Type: application/json" \
  -d '{"model_id": "speaches-ai/Kokoro-82M-v1.0-ONNX"}'
```

## Startup Preload

To automatically download and preload a model on startup, set the environment variables:

```bash
STT_MODEL_PRELOAD=Systran/faster-whisper-medium
TTS_MODEL_PRELOAD=speaches-ai/Kokoro-82M-v1.0-ONNX
```

These trigger a download (if needed) followed by a memory load during server startup. The runtime preload API described above can be used at any time afterward.
