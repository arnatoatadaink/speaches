# EXEC-5-1: Qwen-ASR アーキテクチャ調査 + CT2変換可否確認

**調査日**: 2026-06-26  
**タスク**: EXEC-5-1

---

## 1. HuggingFace モデル ID

| モデル | HF Model ID | パラメータ数 | 備考 |
|--------|------------|------------|------|
| Qwen3-ASR-0.6B | `Qwen/Qwen3-ASR-0.6B` | ~0.9B (0.6B LLM + 180M AuT encoder) | 軽量版 |
| Qwen3-ASR-1.7B | `Qwen/Qwen3-ASR-1.7B` | ~2B (1.7B LLM + 300M AuT encoder) | 標準版 |
| Qwen3-ASR-1.7B-JA | `neosophie/Qwen3-ASR-1.7B-JA` | ~2B | 日本語特化 fine-tune |
| Qwen3-ASR-JA-EN | `voiceping-ai/qwen3-asr-ja-en-speech-translation` | ~2B | JA-EN 翻訳特化 |
| ForcedAligner | `Qwen/Qwen3-ForcedAligner-0.6B` | ~0.6B | タイムスタンプ整合用 |

> **Note**: 旧モデル (Qwen-Audio, Qwen2-Audio) は音声対話 LLM であり純粋な ASR 用途には向かない。
> Qwen3-ASR が Qwen チームによる専用 ASR モデル系列。

---

## 2. アーキテクチャ

### 2.1 モデル構造

Qwen3-ASR は **Speech-LLM アーキテクチャ**:

```
音声入力 (16kHz)
  → Mel spectrogram (128 bins, n_fft=400, hop_length=160, Hann window)
  → AuT Encoder (attention-encoder-decoder, 8倍ダウンサンプリング)
      0.6B: 180M params, hidden_size=896
      1.7B: 300M params, hidden_size=1024
  → Projector (896/1024 → Qwen3 hidden dim)
  → Qwen3 LLM decoder (0.6B / 1.7B)
  → テキスト出力
```

### 2.2 音声前処理

Whisper と同一のメル変換パラメータ:
- サンプルレート: 16kHz
- メルビン数: 128
- n_fft=400, hop_length=160, Hann window, Slaney mel scale
- 周波数範囲: 0-8kHz

### 2.3 Whisper 互換性

**Whisper 非互換**。音声前処理パラメータは同じだが、エンコーダ/デコーダの構造が根本的に異なる:
- Whisper: 純粋な Encoder-Decoder Transformer
- Qwen3-ASR: AuT Encoder + LLM Decoder (multi-modal Speech-LLM)

---

## 3. CT2変換可否 (Plan A 評価)

### 3.1 ctranslate2 対応アーキテクチャ

ct2-transformers-converter が対応するのは:
- **Encoder-Decoder**: Whisper, BART, T5, M2M-100 等
- **Decoder-only**: GPT-2, Llama, Qwen2, Mistral 等
- **Encoder-only**: BERT 系

### 3.2 判断: **Plan A (CT2変換) 非対応**

Qwen3-ASR は「AuT エンコーダ + Qwen3 LLM デコーダ」の組み合わせによる multi-modal Speech-LLM であり、ct2-transformers-converter では変換不可。

- `faster_whisper` の再利用: **不可** (Whisper CT2 形式専用)
- `ctranslate2` 直接利用: **不可** (アーキテクチャ非対応)
- HF 上の CT2 変換済みモデル: **存在しない** (GGUF/ONNX のみ)

---

## 4. 利用可能な変換済みモデル

| フォーマット | モデル ID | 備考 |
|------------|---------|------|
| GGUF | `cstr/qwen3-asr-0.6b-GGUF` | llama.cpp 向け |
| GGUF | `cstr/qwen3-asr-1.7b-GGUF` | llama.cpp 向け |
| ONNX | `andrewleech/qwen3-asr-1.7b-onnx` | 2ステージ pipeline (encoder + autoregressive decoder) |
| MLX | `aufklarer/Qwen3-ASR-0.6B-MLX-4bit` | Apple Silicon 専用 |
| CoreML | `FluidInference/qwen3-asr-0.6b-coreml` | Apple 専用 |

---

## 5. 推奨実装パス

### 5.1 transformers / qwen-asr パッケージ (推奨)

```python
from qwen_asr import Qwen3ASRModel

model = Qwen3ASRModel.from_pretrained("Qwen/Qwen3-ASR-0.6B")
results = model.transcribe(audio="path/to/audio.wav")
```

インストール:
```bash
uv add qwen-asr   # transformers バックエンド
# または
uv add "qwen-asr[vllm]"  # vLLM バックエンド
```

### 5.2 ONNX Runtime パス (代替)

`andrewleech/qwen3-asr-1.7b-onnx` は Encoder + autoregressive Decoder の 2 ステージ ONNX モデル。推論パイプラインを自前実装する必要があるため、transformers パスより実装コストが高い。

---

## 6. 日本語認識性能

### 6.1 既存調査 (docs/memory/project_stt-accuracy-findings.md) との比較

既存知見:
- Whisper medium: 最安定 (hallucination なし)
- Whisper large: ハルシネーション
- 男声: 全般的に精度低下

### 6.2 Qwen3-ASR の日本語性能

`neosophie/Qwen3-ASR-1.7B-JA` の報告値 (IT ドメイン、日本語):

| モデル | CER | WER | 固有名詞 F1 |
|--------|-----|-----|------------|
| Qwen3-ASR-1.7B-JA | **0.089** | **0.216** | **0.651** |
| Whisper | 0.157 | 0.344 | 0.564 |

Whisper に対して CER で約 43% 改善、固有名詞 F1 で約 15% 改善。

### 6.3 対応言語

Qwen3-ASR-1.7B は 30 言語 + 22 中国語方言をサポート:
- 英語、日本語、中国語、韓国語、ドイツ語、フランス語、スペイン語 等

---

## 7. VRAM 推定 (INFRA-2 連携)

| モデル | 精度 | 推定 VRAM |
|--------|------|---------|
| Qwen3-ASR-0.6B | bfloat16 | ~1.8GB |
| Qwen3-ASR-1.7B | bfloat16 | ~4.0GB |
| Qwen3-ASR-1.7B-JA | bfloat16 | ~4.0GB |

**WSL2 環境での GPU 推論**: 現状の空き VRAM ~200MB に対して最小モデルでも ~1.8GB 必要。**GPU 推論は不可、CPU 推論が前提**。

CPU 推論のレイテンシ目標 (EXEC-5-4): 5秒音声あたり ≤5秒。1.7B モデルが CPU でこの制約を満たすかは EXEC-5-2 で検証。

---

## 8. 判断まとめ

| 項目 | 結論 |
|------|------|
| Plan A (CT2変換) | **不可** - ct2-transformers-converter がアーキテクチャ非対応 |
| faster-whisper 再利用 | **不可** - Whisper CT2 専用 |
| 新規 executor 必要性 | **必要** - `qwen_asr.py` を新規作成 |
| 推奨推論バックエンド | `qwen-asr` Python パッケージ (transformers) |
| 優先モデル | `Qwen/Qwen3-ASR-0.6B` で CPU 動作確認後 `1.7B-JA` で精度評価 |
| GPU 推論 | 現 WSL2 環境では不可 (VRAM 不足) → CPU のみ |

---

## 9. 次フェーズ (EXEC-5-2) への引き継ぎ

**Plan A から Plan B に変更**: CT2 変換不可のため EXEC-5-2 の内容を以下に更新:

1. `uv add qwen-asr` でパッケージインストール
2. `Qwen/Qwen3-ASR-0.6B` の CPU 推論動作確認
3. `Qwen3ASRModel.transcribe()` で短音声の文字起こし動作確認
4. レイテンシ計測 (5秒音声での応答時間)
5. `Qwen/Qwen3-ASR-1.7B-JA` での CPU 推論確認

CT2 変換コマンドは不要。HF hub からの直接 `from_pretrained()` ロードが前提。

---

## 参考

- Qwen3-ASR GitHub: https://github.com/QwenLM/Qwen3-ASR
- Qwen3-ASR HuggingFace collection: https://huggingface.co/collections/Qwen/qwen3-asr
- Qwen3-ASR Technical Report: https://arxiv.org/pdf/2601.21337
- Japanese fine-tune: https://neosophie.com/en/blog/20260427-qwen-finetuned-model
- ONNX 版: https://huggingface.co/andrewleech/qwen3-asr-1.7b-onnx
- CTranslate2 supported models: https://github.com/OpenNMT/CTranslate2
