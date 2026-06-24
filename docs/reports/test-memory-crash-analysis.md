# テスト環境メモリ不足クラッシュ分析レポート

**日付**: 2026-06-24  
**環境**: WSL2 (Linux 6.6.87.2-microsoft-standard-WSL2)

---

## 環境スペック

| リソース | 容量 | 使用中 | 空き |
|----------|------|--------|------|
| システム RAM | 16 GB | 6.6 GB | 9.0 GB (available) |
| Swap | 4.0 GB | 0 B | 4.0 GB |
| **GPU VRAM (RTX 4060)** | **8,188 MB** | **7,801 MB** | **142 MB** |

GPU 使用率: 100% (テスト実行時)

---

## 症状

`pytest tests/` で統合テストを実行すると、モデルのロード/推論時にプロセスが `SIGABRT` で即死する。Python の例外処理を経由せず、C/C++ ネイティブレベルで `abort()` が呼ばれるため、pytest の結果は `ERROR` ではなく **プロセス消滅** となり、出力ファイルが 0 バイトになるケースがある。

```
Fatal Python error: Aborted

Thread 0x00007263c18d36c0 (most recent call first):
  File "faster_whisper/transcribe.py", line 1358 in encode  ← CTranslate2 C++ バックエンド
```

---

## 根本原因: GPU VRAM 枯渇

| 要因 | 詳細 |
|------|------|
| 空き VRAM | **142 MB** (8,188 MB 中) |
| CTranslate2 のデフォルトデバイス | `auto` → CUDA が検出されるため GPU に載せようとする |
| ORT (Kokoro等) のデフォルト | `CUDAExecutionProvider` 優先度 100 |
| VRAM 消費元 | WSL2 の Xwayland + ホスト側のディスプレイドライバ等で約 7.8 GB 占有 |

whisper-tiny.en モデル (ディスク 75 MB) でも、CTranslate2 が GPU にロードする際に **150-300 MB** の VRAM 確保が必要。142 MB の空きでは割り当てに失敗し、CTranslate2 の C++ レイヤーが `abort()` を呼ぶ。

Kokoro-82M-v1.0-ONNX (ディスク 338 MB) は ORT の `CUDAExecutionProvider` 経由でさらに大きな VRAM 確保を試みるため、同様に失敗する。

---

## 影響を受けるテスト

### クラッシュ確定 (モデルロードで SIGABRT)

| テストファイル | モデル | エンジン | VRAM 推定要求 |
|---------------|--------|----------|---------------|
| `api_timestamp_granularities_test.py` | `Systran/faster-whisper-tiny.en` | CTranslate2 (GPU) | ~200-300 MB |
| `model_manager_test.py` | `Systran/faster-whisper-tiny.en` | CTranslate2 (GPU) | ~200-300 MB |
| `sse_test.py` | `Systran/faster-whisper-tiny.en` | CTranslate2 (GPU) | ~200-300 MB |
| `speech_test.py` | `speaches-ai/Kokoro-82M-v1.0-ONNX` | ONNX Runtime (GPU) | ~400-600 MB |
| `vad_test.py` | silero-vad (ONNX) | ONNX Runtime (GPU) | ~50-100 MB |

### クラッシュ可能性あり (未ダウンロードモデル)

| テストファイル | モデル | 状態 |
|---------------|--------|------|
| `diarization_test.py` | `pyannote/speaker-diarization-community-1` | 未キャッシュ (ダウンロード+ロードで失敗の可能性) |
| `speech_embedding_test.py` | `pyannote/wespeaker-voxceleb-resnet34-LM` | 未キャッシュ |

### 影響なし (モデル不要の単体テスト)

| テストファイル | テスト数 | 状態 |
|---------------|----------|------|
| `config_manager_test.py` | 16 | PASS |
| `api_tts_forwarder_test.py` | 15 | PASS |
| `config_test.py` | 20 | PASS |
| `config_api_test.py` | 11 | PASS |
| `text_utils_test.py` | 6 | PASS |
| `auth_test.py` | - | PASS (モデル不要) |
| `realtime_api_test.py` | - | PASS (unit test のみ) |

### 環境依存 (外部 API キー必要)

| テストファイル | 必要な環境変数 |
|---------------|---------------|
| `api_chat_test.py` (openai パラメータ) | `OPENAI_API_KEY` |
| `openai_transcription_test.py` | `OPENAI_API_KEY` |
| `openai_timestamp_granularities_test.py` | `OPENAI_API_KEY` |

---

## クラッシュフローの詳細

```
pytest collect
  → pull_model_without_cleanup fixture (HTTP ダウンロード)
    → create_app() → ConfigManager → ExecutorRegistry
      → WhisperModelManager._load_fn()
        → faster_whisper.WhisperModel(device="auto")
          → CTranslate2: device="auto" → CUDA 検出 → GPU ロード試行
            → cudaMalloc() 失敗 (VRAM 不足)
              → CTranslate2 C++ abort()
                → SIGABRT → プロセス即死
```

**重要**: `abort()` は Python の例外チェーンをバイパスするため:
- `try/except` で捕捉不可
- pytest の `--timeout` も無効 (タイムアウト前にプロセスが消滅)
- テスト結果 XML も不完全になる

---

## 対策案

### 短期: テスト実行環境の分離

| 対策 | 効果 | 実装コスト |
|------|------|-----------|
| **A. `WHISPER__INFERENCE_DEVICE=cpu` 環境変数指定** | CTranslate2 を CPU 強制 → VRAM 不要 | 低 (pytest 設定に追加) |
| **B. `UNSTABLE_ORT_OPTS__EXCLUDE_PROVIDERS='["CUDAExecutionProvider"]'`** | ORT も CPU 強制 | 低 (pytest 設定に追加) |
| **C. pytest marker で GPU テストを分離** | `@pytest.mark.gpu` を付与し、デフォルトでは除外 | 中 |

**推奨**: A + B の組み合わせ。`conftest.py` または `pyproject.toml` の `[tool.pytest.ini_options]` で環境変数を設定する。

```toml
# pyproject.toml
[tool.pytest.ini_options]
env = [
    "WHISPER__INFERENCE_DEVICE=cpu",
    "UNSTABLE_ORT_OPTS__EXCLUDE_PROVIDERS=[\"CUDAExecutionProvider\",\"TensorrtExecutionProvider\"]",
]
```

### 中期: CTranslate2 の VRAM 割り当て失敗をグレースフルに処理

CTranslate2 の `abort()` は Python から捕捉できないため、対処は限定的。

| 対策 | 詳細 |
|------|------|
| **D. ロード前 VRAM チェック** | `torch.cuda.mem_get_info()` で空き VRAM を確認し、不足時は CPU にフォールバック |
| **E. CTranslate2 の device fallback** | `device="auto"` を廃止し、明示的に `device="cuda"` + `try` → fallback `device="cpu"` (ただし abort は捕捉不可) |
| **F. subprocess でモデルロードを隔離** | 子プロセスでロードし、abort 時は親プロセスが検知して CPU にフォールバック |

**推奨**: D (VRAM 事前チェック) が最も実用的。

### 長期: CI/CD パイプライン設計

| 対策 | 詳細 |
|------|------|
| テストレベル分離 | Unit (モデル不要) → Integration (CPU モデル) → GPU Integration (GPU 必須) |
| CI GPU ランナー | 専用 VRAM 確保済みの GPU ランナーで GPU テストを実行 |
| WSL2 VRAM 制限の文書化 | 開発者向けに VRAM 共有の制約を明記 |

---

## WSL2 固有の VRAM 問題

WSL2 環境では、ホスト Windows のディスプレイドライバ・Xwayland が GPU VRAM を大量消費する。

```
nvidia-smi 出力:
  Memory-Usage: 7801MiB / 8188MiB
  Processes:
    /Xwayland  (GPU Memory: N/A — WSL2 では正確に表示されない)
```

RTX 4060 の 8 GB VRAM のうち、WSL2 のオーバーヘッドで **常時 ~7.8 GB** が消費され、ML モデルに使える VRAM は **実質 ~400 MB 以下**。tiny.en モデル (75 MB on disk) ですらロード不可。

WSL2 でのテスト実行は実質的に **CPU オンリー** を前提とする必要がある。

---

## まとめ

| 分類 | テスト数 | 現状 | 原因 |
|------|----------|------|------|
| 単体テスト (モデル不要) | 68+ | PASS | - |
| 統合テスト (モデル必要) | 100+ | CRASH (SIGABRT) | GPU VRAM 不足 (142 MB 空き) |
| 外部 API テスト | 20+ | ERROR | `OPENAI_API_KEY` 未設定 |

**即時対応**: テスト実行時に `WHISPER__INFERENCE_DEVICE=cpu` を設定すれば、VRAM 不足による abort を回避し、CPU で統合テストを実行可能。
