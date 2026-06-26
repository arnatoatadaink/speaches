# EXEC-5-5: Kokoro TTS 日本語音素化問題 - 根本原因調査

**実施日**: 2026-06-26
**タスク**: EXEC-5-5
**前提**: EXEC-5-4 ベンチマーク中に日本語 TTS 音声が崩壊することが判明。

---

## 1. 症状

| 入力テキスト | TTS音声をSTTで聞き起こした結果 (Qwen) | 期待値 |
|-------------|--------------------------------------|--------|
| はい、わかりました。 | ヒーロー禁止いた。 | はい、わかりました。 |
| 田中太郎と申します。 | and Chinese aleta and Chinese... | 田中太郎と申します。 |
| カフェラテのホットとクロワッサンをください。 | クウェイテのホット特徴不足。 | カフェラテのホットとクロワッサンをください。 |

サーバーログに以下の警告が記録される:

```
WARNING:phonemizer:warning:139:1 utterances containing language switches on lines 1
WARNING:phonemizer:warning:143:extra phones may appear in the "ja" phoneset
```

---

## 2. 根本原因

### 2.1 kokoro-onnx の音素化パイプライン

`kokoro-onnx` の `Tokenizer.phonemize()` は espeak-ng バックエンドのみを使用する:

```python
def phonemize(self, text, lang="en-us", norm=True) -> str:
    """
    lang can be 'en-us' or 'en-gb'  # <-- ドキュメント自体が英語のみと明示
    """
    phonemes = phonemizer.phonemize(
        text, lang, preserve_punctuation=True, with_stress=True
    )
```

この tokenizer は **en-us / en-gb のみ正しく動作するように設計されている**。

### 2.2 espeak-ng による日本語音素化の問題

`lang='ja'` を指定すると espeak-ng は動作するが、以下の問題が発生する:

1. **Language switch 検出**: espeak-ng が平仮名/漢字を「別言語」として検出し、内部で言語切り替えを行う
2. **Phoneme セット不一致**: espeak-ng が出力する日本語 IPA 音素 (例: `hɑɪ`, `wɑkɑɾimɑɕitɑ`) は Kokoro 日本語モデルの学習データと一致しない
3. **Kokoro 日本語モデルの期待**: 日本語 Kokoro モデルは `misaki` (pyopenjtalk/MeCab ベース) で生成した音素で学習されている

### 2.3 misaki との比較

| 音素化ツール | "はい" の音素出力例 | Kokoro JA モデルとの互換性 |
|-------------|-------------------|--------------------------|
| espeak-ng (ja) | `hæɪ` 相当 | 不一致 → 音声崩壊 |
| misaki (公式) | モデル学習時と同一形式 | 一致 → 正常動作 |

---

## 3. 対処

### 3.1 実施済み: Kokoro executor への日本語ガード追加

`src/speaches/executors/kokoro.py` に日本語テキスト検出ガードを追加した。
平仮名・片仮名・漢字を含むテキストに Japanese voice を使用した場合、
サイレントに壊れた音声を生成するのではなく、明示的なエラーを返す:

```python
if voice_language == "ja" and _JA_PATTERN.search(request.text):
    raise ValueError(
        "Japanese text synthesis is not supported by kokoro-onnx: its tokenizer uses "
        "espeak-ng (en-us/en-gb only) and produces phonemes incompatible with the "
        "Japanese Kokoro model. Use VoiceVox (EXEC-6) or a misaki-based integration."
    )
```

### 3.2 未実施: 日本語 TTS の根本解決

以下の 2 つのアプローチが考えられるが、**EXEC-6 (VoiceVox) で日本語 TTS を置き換える方針**のため、本タスクでは実施しない:

| アプローチ | 概要 | 備考 |
|-----------|------|------|
| misaki 統合 | `uv add misaki[ja]` + Kokoro executor に JA 音素化パス追加 | EXEC-5-6 として登録済み |
| VoiceVox API | ローカル VoiceVox サーバ経由で日本語 TTS | EXEC-6 として登録済み、推奨パス |

---

## 4. 日本語 STT ベンチマークへの影響

- EXEC-5-4 の日本語 CER 評価は TTS 品質問題により **評価不能**
- EXEC-6 (VoiceVox) または EXEC-5-6 (misaki) の完了後に再評価する
- 英語 STT ベンチマーク結果 (Qwen3-ASR-0.6B vs Whisper-medium) は有効 (EXEC-5-4 参照)

---

## 5. 関連タスク

| タスク | 内容 |
|-------|------|
| EXEC-5-4 | STT 精度ベンチマーク (日本語評価不能が判明したタスク) |
| EXEC-5-6 | misaki 統合による Kokoro JA 音素化修正 (pending) |
| EXEC-6 | VoiceVox API TTS executor 実装 (推奨パス) |

---

## 参考

- kokoro-onnx tokenizer: `.venv/lib/python3.12/site-packages/kokoro_onnx/tokenizer.py`
- misaki: https://github.com/hexgrad/misaki
- EXEC-5-4 ベンチマーク結果: [docs/reports/EXEC-5-4_stt-benchmark.md](EXEC-5-4_stt-benchmark.md)
