#!/usr/bin/env python3
"""
Diagnose STT accuracy for a given text by running TTS then transcribing with one or more models.

Usage:
  uv run scripts/diagnose_stt.py --text "すみません、アイスコーヒーをひとつお願いします。" --voice jf_alpha --language ja
  uv run scripts/diagnose_stt.py --text "Yes, I understand." --voice af_heart --language en --models Qwen/Qwen3-ASR-0.6B
  uv run scripts/diagnose_stt.py --audio /path/to/audio.wav --language en
"""

import argparse
import io
from pathlib import Path
import sys
import tempfile
import time

import numpy as np
import requests
import soundfile as sf

DEFAULT_SPEACHES_URL = "http://localhost:8004"
DEFAULT_TTS_MODEL = "speaches-ai/Kokoro-82M-v1.0-ONNX"
DEFAULT_STT_MODELS = [
    "Qwen/Qwen3-ASR-0.6B",
    "Systran/faster-whisper-medium",
]
DEFAULT_VOICE = "af_heart"
DEFAULT_LANGUAGE = "en"


def generate_tts(text: str, voice: str, tts_model: str, base_url: str) -> bytes:
    resp = requests.post(
        f"{base_url}/v1/audio/speech",
        json={"input": text, "model": tts_model, "voice": voice, "response_format": "wav"},
        timeout=60,
    )
    resp.raise_for_status()
    return resp.content


def transcribe_via_api(wav_bytes: bytes, model: str, language: str, base_url: str) -> tuple[str, float]:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(wav_bytes)
        tmp = Path(f.name)
    try:
        t0 = time.perf_counter()
        with tmp.open("rb") as af:
            resp = requests.post(
                f"{base_url}/v1/audio/transcriptions",
                files={"file": ("audio.wav", af, "audio/wav")},
                data={"model": model, "language": language},
                timeout=180,
            )
        elapsed = time.perf_counter() - t0
        resp.raise_for_status()
        return resp.json().get("text", "").strip(), elapsed
    finally:
        tmp.unlink()


def get_audio_info(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    buf = io.BytesIO(wav_bytes)
    data, sr = sf.read(buf, dtype="float32")
    return data, sr


def save_resampled(data: np.ndarray, sr: int, out_path: Path) -> None:
    try:
        import scipy.signal

        target_sr = 16000
        if sr != target_sr:
            num_samples = int(len(data) * target_sr / sr)
            data = scipy.signal.resample(data, num_samples).astype(np.float32)
            sr = target_sr
        sf.write(str(out_path), data, sr)
        print(f"Saved 16kHz audio: {out_path}")
    except ImportError:
        print("scipy not available, skipping 16kHz resample save")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Diagnose STT quality by running TTS -> transcription pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--text", "-t", help="Text to synthesize via TTS then transcribe")
    source.add_argument("--audio", "-a", type=Path, help="Path to existing audio file (skips TTS)")

    parser.add_argument(
        "--voice",
        "-v",
        default=DEFAULT_VOICE,
        help=f"TTS voice to use (default: {DEFAULT_VOICE})",
    )
    parser.add_argument(
        "--language",
        "-l",
        default=DEFAULT_LANGUAGE,
        help=f"Language code for STT (default: {DEFAULT_LANGUAGE})",
    )
    parser.add_argument(
        "--models",
        "-m",
        nargs="+",
        default=DEFAULT_STT_MODELS,
        metavar="MODEL_ID",
        help=f"STT model IDs to test (default: {' '.join(DEFAULT_STT_MODELS)})",
    )
    parser.add_argument(
        "--tts-model",
        default=DEFAULT_TTS_MODEL,
        help=f"TTS model ID (default: {DEFAULT_TTS_MODEL})",
    )
    parser.add_argument(
        "--url",
        "-u",
        default=DEFAULT_SPEACHES_URL,
        help=f"Speaches API base URL (default: {DEFAULT_SPEACHES_URL})",
    )
    parser.add_argument(
        "--save-audio",
        type=Path,
        metavar="PATH",
        help="Save TTS output WAV to this path (also saves 16kHz resampled version as PATH.16k.wav)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if args.audio:
        print(f"Loading audio from: {args.audio}")
        wav_bytes = args.audio.read_bytes()
    else:
        print(f"Generating TTS: '{args.text}'")
        print(f"  voice={args.voice}  tts_model={args.tts_model}")
        try:
            wav_bytes = generate_tts(args.text, args.voice, args.tts_model, args.url)
        except requests.HTTPError as e:
            print(f"TTS failed: {e}", file=sys.stderr)
            sys.exit(1)
        print(f"TTS audio size: {len(wav_bytes)} bytes")

    data, sr = get_audio_info(wav_bytes)
    duration = len(data) / sr
    print(f"Audio: sr={sr}Hz, duration={duration:.2f}s, shape={data.shape}")

    if args.save_audio:
        args.save_audio.write_bytes(wav_bytes)
        print(f"Saved audio: {args.save_audio}")
        save_resampled(data, sr, args.save_audio.with_suffix(".16k.wav"))

    print(f"\nTranscribing with language='{args.language}':")
    print("-" * 60)

    for model_id in args.models:
        print(f"\n[{model_id}]")
        try:
            text, elapsed = transcribe_via_api(wav_bytes, model_id, args.language, args.url)
            rtf = elapsed / duration if duration > 0 else float("inf")
            pass_latency = elapsed <= 5.0
            print(f"  latency : {elapsed:.2f}s  RTF={rtf:.2f}x  {'PASS' if pass_latency else 'FAIL (>5s)'}")
            print(f"  output  : '{text}'")
        except requests.HTTPError as e:
            print(f"  ERROR: {e}", file=sys.stderr)
        except requests.ConnectionError as e:
            print(f"  CONNECTION ERROR (is server running at {args.url}?): {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
