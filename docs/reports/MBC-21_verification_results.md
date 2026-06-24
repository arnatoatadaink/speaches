# MBC-21 Verification Results: tts-cli (kokoro.cpp) Binary Testing

Date: 2026-06-24

## Environment

- Binary: `tts-cli` (TTS.cpp) at `~/.local/bin/tts-cli`
- Model: `mmwillet2/Kokoro_GGUF` (Kokoro_espeak_Q8.gguf, 177.6 MB)
- Platform: Linux (WSL2), CPU only

## Verification Results

| # | Item | Result | Notes |
|---|------|--------|-------|
| 1 | CLI flags match code | OK | `--model-path`, `--prompt`, `--voice`, `--save-path`, `--n-threads`, `--use-metal` all present |
| 2 | `--voice` value format | OK | Name string (e.g. `af_heart`), not a file path. Invalid name causes SIGABRT (exit -6) |
| 3 | Output WAV sample rate | OK | 24000 Hz confirmed, matches `SAMPLE_RATE` constant |
| 4 | `--voices-dir` flag | N/A | Does not exist in CLI. Voices embedded in GGUF model |
| 5 | Error stderr format | OK | Errors go to stderr, captured by `capture_output=True`. Exit code is -6 (SIGABRT), `returncode != 0` catches it |
| 6 | Timeout 120s | OK | Short text (~30 chars) generates in ~6s on CPU/Q8. 120s is generous but reasonable |
| 7 | HfModelFilter tags | Partial | `filter=['gguf', 'text-to-speech']` with `model_name='Kokoro'` returns 4 models. `hexgrad/Kokoro-82M-v1.1-GGUF` (referenced in handoff) does not exist on HuggingFace |
| 8 | `_resolve_gpu_backend()` | OK | Linux: `auto->cpu`, `metal->cpu` (with warning), `cpu->cpu` |
| 9 | `voices_dir` parameter | OK | `_find_voices_dir()` returns None for mmwillet2 model (no voices/ dir). Not passed to subprocess. No issue |
| 10 | tempfile delete=True | OK | `sf.read()` within `with` block works correctly on Linux. tts-cli writes, soundfile reads, cleanup on exit |

## Bug Found and Fixed

**KokoroCppModelFileSet Pydantic Path resolution failure**

`from __future__ import annotations` + `Path` under `TYPE_CHECKING` caused `KokoroCppModelFileSet` to fail at runtime with:
```
KokoroCppModelFileSet is not fully defined; you should define Path, then call KokoroCppModelFileSet.model_rebuild()
```

This was a production bug in the `get_model_files()` load path. Fixed by moving `from pathlib import Path` to top-level runtime imports.

## Limitations

- `--voice` must be a valid kokoro voice name; invalid names cause SIGABRT. The speaches voice-mapping layer must emit valid names
- Timeout tested only on short text (~6s for ~2s audio, CPU/Q8); long texts untested
- Windows `delete=True` tempfile read untested (Linux-only verification)
- `--use-metal` untested (requires macOS)

## Available CLI Flags (not used by speaches)

| Flag | Description |
|------|-------------|
| `--temperature (-t)` | Generation temperature (default 1.0) |
| `--repetition-penalty (-r)` | Repetition penalty (default 1.0) |
| `--top-p (-tp)` | Sampling probability (default 1.0) |
| `--topk (-tk)` | Nucleus sampling (default 50) |
| `--espeak-voice-id (-eid)` | Phonemization language ID |
| `--vad (-va)` | Voice activity detection |
| `--play` | Immediate playback |
| `--max-tokens (-mt)` | Max audio tokens |
| `--conditional-prompt (-cp)` | Conditional prompt |
| `--text-encoder-path (-tep)` | Text encoder model path |
