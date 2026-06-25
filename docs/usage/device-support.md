# Device Support Matrix

This page documents which hardware acceleration backends are available for each inference engine in speaches.

## Design Principle

Each engine uses its own device configuration mechanism. There is no unified device type — configure acceleration through the engine-specific settings described below.

## Python Engines

| Engine | Task | Runtime | CUDA | ROCm | CPU | Configuration |
|--------|------|---------|------|------|-----|---------------|
| **Whisper** (faster-whisper) | STT | CTranslate2 | Yes | No | Yes | `WHISPER__INFERENCE_DEVICE` |
| **Parakeet** | STT | ONNX Runtime | Yes | Yes (*1) | Yes | `UNSTABLE_ORT_OPTS__*` |
| **Piper** | TTS | ONNX Runtime | Yes | Yes (*1) | Yes | `UNSTABLE_ORT_OPTS__*` (shared) |
| **Kokoro** | TTS | ONNX Runtime | Yes | Yes (*1) | Yes | `UNSTABLE_ORT_OPTS__*` (shared) |
| **Silero VAD** | VAD | ONNX Runtime | Yes | Yes (*1) | Yes | `UNSTABLE_ORT_OPTS__*` (shared) |
| **Wespeaker** | Speaker Embedding | PyTorch | Yes | No | Yes | Auto-detect (not configurable) |
| **Pyannote** | Diarization | PyTorch | Yes | No | Yes | Auto-detect (not configurable) |

(*1) ROCm support for ONNX Runtime engines requires `onnxruntime-rocm` package (MIGraphX ExecutionProvider). ONNX Runtime does not have a Vulkan ExecutionProvider.

## C++ Engines

| Engine | Task | Runtime | CUDA | ROCm/HIP | Vulkan | CPU | Binding | Configuration |
|--------|------|---------|------|----------|--------|-----|---------|---------------|
| **whisper.cpp** | STT | GGML | Yes | Yes | Yes | Yes | pywhispercpp | `WHISPER_CPP__*` |
| **kokoro.cpp** | TTS | GGML | No | No | No | Yes | subprocess | `KOKORO_CPP__*` |

whisper.cpp expands the GPU backend coverage to include Vulkan and native ROCm/HIP, which are not available through the Python engines. kokoro.cpp (TTS.cpp) currently only supports Metal (macOS) GPU acceleration; CUDA/Vulkan support is expected in future TTS.cpp releases.

C++ engines are **optional** and registered only when their runtime is available:
- **whisper.cpp**: requires `pywhispercpp` Python package (`pip install pywhispercpp`)
- **kokoro.cpp**: requires `tts-cli` binary ([TTS.cpp](https://github.com/mmwillet/TTS.cpp)) in PATH

## Configuration Reference

### Whisper (CTranslate2)

```bash
# Device selection: "auto", "cuda", or "cpu"
# "auto" resolves to "cuda" if CUDA is available and has sufficient VRAM (>=150MB free),
# otherwise falls back to "cpu". This prevents CTranslate2 abort() on VRAM exhaustion.
WHISPER__INFERENCE_DEVICE=auto

# GPU device index (for multi-GPU systems)
WHISPER__DEVICE_INDEX=0

# Quantization type
WHISPER__COMPUTE_TYPE=default

# CPU thread count (0 = auto)
WHISPER__CPU_THREADS=0
```

### ONNX Runtime Engines (Parakeet, Piper, Kokoro, VAD)

All ONNX Runtime-based engines share the same `UNSTABLE_ORT_OPTS__*` configuration.

```bash
# Exclude specific providers (JSON array)
UNSTABLE_ORT_OPTS__EXCLUDE_PROVIDERS='["TensorrtExecutionProvider"]'

# Set provider priority (JSON object, higher value = higher priority)
UNSTABLE_ORT_OPTS__PROVIDER_PRIORITY='{"CUDAExecutionProvider": 100}'

# Provider-specific options (JSON object)
UNSTABLE_ORT_OPTS__PROVIDER_OPTS='{"CUDAExecutionProvider": {"cudnn_conv_algo_search": "DEFAULT"}}'
```

The default configuration excludes `TensorrtExecutionProvider` and prioritizes `CUDAExecutionProvider`.

If ROCm providers (`ROCMExecutionProvider`, `MIGraphXExecutionProvider`) are listed in `provider_priority` but not actually available at startup, speaches logs a warning and automatically adds them to `exclude_providers`.

### whisper.cpp

Requires `pywhispercpp` Python package. If not installed, the whisper_cpp executor is not registered.

```bash
# GPU backend: "auto", "cuda", "vulkan", "rocm", or "cpu"
WHISPER_CPP__GPU_BACKEND=auto

# GPU device index (for multi-GPU systems)
WHISPER_CPP__DEVICE_ID=0

# CPU thread count
WHISPER_CPP__N_THREADS=4
```

Models are identified by HuggingFace model card tags (`whisper.cpp` tag + `automatic-speech-recognition` task).

### kokoro.cpp

Requires `tts-cli` binary ([TTS.cpp](https://github.com/mmwillet/TTS.cpp)) in PATH. If not found, the kokoro_cpp executor is not registered.

```bash
# GPU backend: "auto", "metal", or "cpu"
# "auto" selects Metal on macOS, CPU elsewhere
KOKORO_CPP__GPU_BACKEND=auto

# CPU thread count
KOKORO_CPP__N_THREADS=4
```

Models are identified by HuggingFace model card tags (`kokoro.cpp` tag + `text-to-speech` task).

### PyTorch Engines (Wespeaker, Pyannote)

PyTorch-based engines automatically detect CUDA availability and move models to GPU when possible. There is no user-configurable device setting for these engines.

## ROCm Support

ROCm acceleration for ONNX Runtime engines requires the `onnxruntime-rocm` package, which provides `MIGraphXExecutionProvider` and `ROCMExecutionProvider`. The standard `onnxruntime-gpu` package only includes CUDA support.

If you have an AMD GPU and want ROCm acceleration:

1. Install `onnxruntime-rocm` instead of `onnxruntime-gpu`
2. Ensure ROCm drivers are installed on your system
3. Add the ROCm provider to `provider_priority`:

```bash
UNSTABLE_ORT_OPTS__PROVIDER_PRIORITY='{"MIGraphXExecutionProvider": 100}'
```

When ROCm providers are listed in `provider_priority` but not actually available at runtime, speaches logs a warning at startup and automatically excludes them to prevent silent failures.

## Vulkan / ROCm Coverage Roadmap

Current Python engines cannot use Vulkan for GPU acceleration. To expand GPU backend coverage:

| Goal | Path |
|------|------|
| STT + Vulkan | whisper.cpp with `GGML_VULKAN=ON` |
| STT + ROCm (native) | whisper.cpp with `GGML_HIP=ON` |
| TTS + Vulkan | kokoro.cpp with `GGML_VULKAN=ON` |
| TTS + ROCm (native) | kokoro.cpp with `GGML_HIP=ON`, or ONNX Runtime MIGraphX EP |
