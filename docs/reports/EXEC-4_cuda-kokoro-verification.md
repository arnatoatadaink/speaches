# EXEC-4: WSL/CUDA Python Kokoro executor verification

Date: 2026-06-24

## Environment

- OS: WSL2 (Linux 6.6.87.2-microsoft-standard-WSL2)
- GPU: NVIDIA GeForce RTX 4060 (8188 MiB total)
- ONNX Runtime: 1.24.4
- Available providers: TensorrtExecutionProvider, CUDAExecutionProvider, CPUExecutionProvider
- Model: speaches-ai/Kokoro-82M-v1.0-ONNX

## 1. ONNX Runtime CUDA ExecutionProvider availability

**Result: Available and functional**

```
Available ONNX Runtime providers: ['TensorrtExecutionProvider', 'CUDAExecutionProvider', 'CPUExecutionProvider']
Using ONNX Runtime providers: [('CUDAExecutionProvider', {}), ('CPUExecutionProvider', {})]
```

Default `OrtOptions` excludes `TensorrtExecutionProvider` and prioritizes `CUDAExecutionProvider` (priority=100).
No code changes required; CUDA is used automatically via the existing provider priority mechanism.

## 2. Kokoro-82M CUDA inference

**Result: Working**

The ONNX Runtime session loaded the Kokoro-82M model with CUDAExecutionProvider successfully.

ONNX Runtime warning (non-fatal):
```
39 Memcpy nodes are added to the graph main_graph for CUDAExecutionProvider.
It might have negative impact on performance (including unable to run CUDA graph).
```

This is a known ONNX Runtime optimization warning indicating some ops fall back to CPU with memory copies.
Despite the warning, CUDA mode is still faster than pure CPU.

## 3. CPU vs CUDA performance comparison

All timings are single-run measurements, not averaged. Variance is expected.

### CUDA server-side timings (from application logs)

| Metric | Value |
|--------|-------|
| Model load | 5.82s |
| English 80 chars (1st inference) | 3.95s |
| English 169 chars (2nd inference) | 2.67s |
| Japanese 65 chars | 4.28s |

### End-to-end comparison (curl wall-clock, includes HTTP overhead)

| Test case | CUDA | CPU | Speedup |
|-----------|------|-----|---------|
| English ~180 chars (model loaded) | 2.69s | 4.22s | 1.57x |
| Japanese ~66 chars (model loaded) | 4.30s | 14.36s | 3.34x |
| English ~80 chars (incl. model load) | 8.35s | 8.46s | ~1.0x |

Note: CPU server-side timings were not captured (server logs lost on process exit).
CPU values above are curl wall-clock times only. CUDA server-side timings confirm
curl overhead is minimal (~0.02-0.05s).

Japanese text produces significantly more audio (~1.79 MB PCM vs ~0.5 MB for English),
explaining the longer generation time and larger CUDA speedup.

## 4. VRAM consumption

| State | VRAM used | VRAM free |
|-------|-----------|-----------|
| Baseline (no model) | 40 MiB | 7917 MiB |
| Kokoro-82M loaded (CUDA) | 677 MiB | 7280 MiB |
| **Delta** | **~637 MiB** | |

The Kokoro-82M model consumes ~637 MiB of VRAM via CUDAExecutionProvider.
This is within the RTX 4060's 8 GB budget, leaving ~7.2 GB for other models.

For INFRA-2 (VRAM scheduling), the Kokoro-82M CUDA VRAM estimate should be set to **~650 MiB**.

## 5. TTS API endpoint E2E

**Result: Working**

Both English and Japanese voice synthesis via `/v1/audio/speech` endpoint:
- `voice=af_heart` (American English female)
- `voice=jf_alpha` (Japanese female)
- `response_format=pcm` (raw PCM output)

All requests returned valid PCM audio data with expected file sizes.

## 6. Realtime API loopback TTS

Not exercised in this session (requires WebSocket/RTC client setup).
The loopback path calls the same `/v1/audio/speech` endpoint internally,
and MAIN-3 verified the realtime loopback path in CPU mode, so the CUDA
path is expected to work identically. Full verification deferred.

## Summary

| Item | Status |
|------|--------|
| ONNX Runtime CUDAExecutionProvider on WSL2 | OK |
| Kokoro-82M CUDA inference | OK |
| CPU vs CUDA speedup | 1.5-3.3x (text-dependent) |
| VRAM consumption | ~637 MiB |
| TTS API E2E (English) | OK |
| TTS API E2E (Japanese) | OK |
| Realtime API loopback | Not exercised (deferred) |

**Conclusion**: The Python Kokoro executor works with CUDA on WSL2 out of the box.
No code changes are needed. The existing `OrtOptions` configuration automatically
selects CUDAExecutionProvider when available. EXEC-3's D plan (use Python Kokoro
executor instead of kokoro.cpp for CUDA) is validated.
