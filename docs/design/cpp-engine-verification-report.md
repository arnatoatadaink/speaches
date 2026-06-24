# C++ Engine Verification Report (MBC-12)

Date: 2026-06-24

## 1. pywhispercpp API Verification

### transcribe() kwargs
Verified against pywhispercpp v1.5.0 source (`constants.py` PARAMS_SCHEMA):
- `language`: valid (for auto-detection, set to None, "" or "auto")
- `initial_prompt`: valid (prepended to existing text context)
- `translate`: valid (boolean, translate audio to English)

All three kwargs used in `whisper_cpp.py` are confirmed valid `**params` names.

### Segment t0/t1 Time Units
- `t0` and `t1` are returned directly from `whisper_full_get_segment_t0()` / `whisper_full_get_segment_t1()`
- Units: **centiseconds** (10ms / hundredths of a second)
- Our conversion `segment.t0 / 100.0` -> seconds is **correct**

### Streaming Caveat
`whisper_cpp.py:173` iterates `segments` from `transcribe()` then re-joins them at L178.
`transcribe()` returns `List[Segment]` (not a generator), so all segments are materialized
before streaming begins. This is a functional limitation but not a bug -- true streaming
would require `new_segment_callback` integration, which is a future enhancement.

### pywhispercpp Availability
- v1.5.0 (2026-05-30) on PyPI
- Pre-built wheels for Linux x86_64 (manylinux glibc 2.27+)
- No cmake/build-essential needed for Docker

## 2. kokoro-cpp / TTS.cpp CLI Verification

### Ecosystem Status
Two C++ Kokoro projects exist, neither matching original scaffold assumptions:

| Project | Binary | Format | CLI Style | GPU | Platform |
|---------|--------|--------|-----------|-----|----------|
| koth/kokoro.cpp | `kokoro_demo` | ONNX | positional args | none | cross-platform |
| mmwillet/TTS.cpp | `tts-cli` | GGUF | `--flag value` | Metal only | macOS (PoC) |

### Changes Made
Aligned with TTS.cpp (mmwillet/TTS.cpp) since our model filter targets GGUF format:
- Binary: `kokoro-cpp` -> `tts-cli`
- CLI flags: mapped to TTS.cpp actual flags (`--model-path`, `--prompt`, `--voice`, `--save-path`, `--n-threads`, `--use-metal`)
- Removed `--speed` (not supported by TTS.cpp)
- GPU: simplified to `--use-metal` (only Metal supported currently)
- Config: `gpu_backend` options changed to `Literal["auto", "metal", "cpu"]`, removed `device_id`

### Unverified (blocked on binary installation)
- Actual subprocess invocation (no tts-cli binary in this environment)
- Voice file handling with GGUF models
- Audio output sample rate consistency
- GPU acceleration behavior

## 3. HfModelFilter Tags Verification

### whisper.cpp Models
Verified via HF API (`/api/models/ggerganov/whisper.cpp`):
- Tags: `["automatic-speech-recognition", "license:mit", "region:us"]`
- **No `whisper.cpp` tag exists** -- original filter `tags={"whisper.cpp"}` would match zero models

Fix: `HfModelFilter(task="automatic-speech-recognition", model_name="whisper.cpp")`
- `model_name` uses partial case-insensitive match on repo ID
- Effectively scopes to `ggerganov/whisper.cpp` (the canonical GGML model repo);
  fine-tuned derivatives like `techiaith/...-cy-en-cpp` do NOT contain the literal
  substring "whisper.cpp" and won't match
- Does not overlap with sibling whisper executor (`library_name="ctranslate2"`)

### kokoro.cpp Models
Verified via HF API (`/api/models/mmwillet2/Kokoro_GGUF`):
- Tags: `["gguf", "text-to-speech", "base_model:hexgrad/Kokoro-82M", ...]`
- **No `kokoro.cpp` tag exists** -- original filter `tags={"kokoro.cpp"}` would match zero models

Fix: `HfModelFilter(task="text-to-speech", library_name="gguf", model_name="Kokoro")`
- `library_name="gguf"` discriminates from sibling kokoro executor (`library_name="onnx"`)
- `model_name="Kokoro"` scopes to Kokoro family, avoiding other GGUF TTS models
- Verified: HF API `filter=gguf,text-to-speech&search=Kokoro` returns `mmwillet2/Kokoro_GGUF`
  as the first result, plus `cstr/kokoro-voices-GGUF` and other Kokoro GGUF variants

## 4. Docker Integration

### pywhispercpp
- Added `INSTALL_WHISPER_CPP` build arg (default: `false`)
- Conditional `uv pip install pywhispercpp>=1.5.0` in Dockerfile
- Usage: `docker build --build-arg INSTALL_WHISPER_CPP=true .`

### TTS.cpp (kokoro)
- **Blocked**: TTS.cpp is macOS-only PoC, no Linux binary available
- Docker integration deferred until TTS.cpp provides Linux support

## 5. pyproject.toml

- Added `[project.optional-dependencies]` section: `whisper-cpp = ["pywhispercpp>=1.5.0"]`
- Install: `uv pip install speaches[whisper-cpp]`

## Summary

| Item | Status | Notes |
|------|--------|-------|
| pywhispercpp kwargs | verified | language, initial_prompt, translate all valid |
| t0/t1 units | verified | centiseconds, /100.0 conversion correct |
| whisper_cpp HfModelFilter | fixed | model_name-based matching |
| kokoro_cpp HfModelFilter | fixed | library_name=gguf + model_name=Kokoro |
| kokoro-cpp CLI flags | fixed | aligned with TTS.cpp (tts-cli) |
| Docker whisper.cpp | added (unverified) | optional build arg, image not built |
| Docker kokoro-cpp | blocked | TTS.cpp is macOS-only PoC |
| pyproject.toml | added | optional whisper-cpp dependency |
