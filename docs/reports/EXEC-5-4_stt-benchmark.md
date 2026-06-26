# EXEC-5-4: STT精度ベンチマーク - Qwen3-ASR-0.6B vs Whisper-medium

**実施日**: 2026-06-26
**タスク**: EXEC-5-4
**前提**: EXEC-5-3 にて QwenAsr executor 実装済み。speaches server (port 8004) で評価。

---

## 1. テスト環境

| 項目 | 値 |
|------|-----|
| OS | WSL2 (Linux 6.6.87.2) |
| CPU | AMD Ryzen 5 5600X 6-Core |
| GPU | RTX 4060 Ti (cuDNN 未インストール: CPU 推論のみ) |
| Whisper 推論デバイス | `WHISPER__INFERENCE_DEVICE=cpu` (cuDNN 非対応のため強制) |
| Qwen3-ASR 推論デバイス | cpu (QwenAsrConfig デフォルト) |
| TTS | Kokoro-82M-v1.0-ONNX (`jf_alpha`, `af_heart`, `am_eric` voice) |
| STT モデル1 | `Qwen/Qwen3-ASR-0.6B` |
| STT モデル2 | `Systran/faster-whisper-medium` |

---

## 2. 方法論

stt_testdata.md に定義した TTS→STT パイプライン:

```
テキスト → TTS (Kokoro) → WAV (24kHz) → API で 16kHz リサンプル → STT → テキスト
```

評価指標:
- 英語: WER (Word Error Rate)
- 日本語: CER (Character Error Rate)
- レイテンシ合格基準: ≤5秒 / 発話

---

## 3. 日本語 TTS 品質問題 (重大発見)

### 3.1 事象

日本語テキストの TTS → STT パイプラインで、両モデルが一致した誤認識を返す:

| 入力テキスト | Qwen3-ASR 出力 | Whisper-medium 出力 |
|-------------|--------------|-------------------|
| はい、わかりました。 | ヒーロー禁止いた。 | 火を禁止いた |
| 田中太郎と申します。 | and Chinese aleta and Chinese... | And Chinese your letter... |
| カフェラテのホットとクロワッサンをください。 | クウェイテのホット特徴不足。 | クエイテノホット特予測試 |

両モデルが「似た誤り」を出力するため、**STT の問題ではなく TTS 音声が不正であると判断**。

### 3.2 根本原因

Kokoro TTS のフォネマイザが日本語テキストを正しく処理できない:

- **平仮名/漢字** → フォネマイザが言語切り替えを検出し英語音素を混在 → 音声が崩壊
- **片仮名ローンワード** → 英語単語として音素化 → 一部正常だが端が欠落
- **男性ボイス (jm_kumo) + 漢字** → 完全に崩壊 ("and Chinese aleta" の繰り返し)

サーバーログに phonemizer 警告が記録される:

```
WARNING:phonemizer:warning:139:1 utterances containing language switches on lines 1
WARNING:phonemizer:warning:143:extra phones may appear in the "ja" phoneset
```

### 3.3 影響

日本語 CER は TTS 品質問題により **評価不能**。英語のみ正式評価対象とした。

---

## 4. 英語 STT ベンチマーク結果

### 4.1 サマリー (15 テストケース)

| モデル | avg WER | avg レイテンシ | ≤5s 合格率 |
|--------|---------|-------------|-----------|
| **Qwen3-ASR-0.6B** | **0.036 (3.6%)** | **3.9s** | **14/15 (93%)** |
| Whisper-medium | 0.064 (6.4%) | 10.8s | 0/15 (0%) |

- Qwen3-ASR は WER で Whisper-medium を **43% 改善**
- Qwen3-ASR のレイテンシは Whisper-medium の **約 1/3**
- Whisper-medium は CPU モードで全件 5s 目標を超過 (9.0〜14.5s)

### 4.2 詳細結果

#### 英語カフェ注文シナリオ

| Case ID | 難易度 | Qwen WER | Qwen 時間 | Whisper WER | Whisper 時間 |
|---------|--------|----------|----------|-------------|-------------|
| EN-CAFE-01a | beginner | 0.000 | 3.6s ✓ | 0.000 | 10.3s ✗ |
| EN-CAFE-01b | beginner | 0.111 | 3.7s ✓ | 0.111 | 10.6s ✗ |
| EN-CAFE-01c | intermediate | 0.000 | 3.6s ✓ | 0.000 | 10.5s ✗ |
| EN-CAFE-02b | intermediate | 0.000 | 2.6s ✓ | 0.400 | 9.9s ✗ |
| EN-CAFE-02c | intermediate | 0.000 | 3.6s ✓ | 0.083 | 10.8s ✗ |
| EN-CAFE-03a | intermediate | 0.111 | 3.5s ✓ | 0.000 | 10.6s ✗ |
| EN-CAFE-03b | beginner | 0.000 | 3.7s ✓ | 0.000 | 10.6s ✗ |

#### 英語面接シナリオ

| Case ID | 難易度 | Qwen WER | Qwen 時間 | Whisper WER | Whisper 時間 |
|---------|--------|----------|----------|-------------|-------------|
| EN-INT-01a | intermediate | 0.000 | 4.6s ✓ | 0.000 | 11.1s ✗ |
| EN-INT-01b | intermediate | 0.000 | 3.2s ✓ | 0.200 | 10.1s ✗ |
| EN-INT-01c | advanced | 0.000 | 3.9s ✓ | 0.000 | 10.6s ✗ |
| EN-INT-02b | advanced | 0.000 | 3.9s ✓ | 0.000 | 10.9s ✗ |

#### エッジケース

| Case ID | 難易度 | Qwen WER | Qwen 時間 | Whisper WER | Whisper 時間 |
|---------|--------|----------|----------|-------------|-------------|
| EDGE-01a (最短: "Yes.") | beginner | 0.000 | 1.6s ✓ | 0.000 | 9.0s ✗ |
| EDGE-01c (60語超の長文) | advanced | 0.065 | 9.3s ✗ | 0.065 | 14.5s ✗ |
| EDGE-02c (日本地名 in EN) | intermediate | 0.250 | 3.5s ✓ | 0.000 | 11.2s ✗ |
| EDGE-03b (数値温度) | intermediate | 0.000 | 4.1s ✓ | 0.100 | 11.0s ✗ |

### 4.3 誤認識パターン分析

#### Qwen3-ASR-0.6B の誤り

| 参照 | 誤認識 | 種類 |
|------|--------|------|
| caffè latte | calf latte | 外来語 (伊語) |
| grande caffè | grand calf | 外来語 (伊語+サイズ) |
| decaf | decap | 略語 |
| Roppongi Hills | Rapungy Hill's | 日本語固有名詞 |

#### Whisper-medium の誤り

| 参照 | 誤認識 | 種類 |
|------|--------|------|
| twelve seventy-five | $12.75 | 数値フォーマット |
| twenty eighteen | 2018 | 年号フォーマット |
| fifteen degrees | 15 degrees | 数値フォーマット |
| a twenty | a 20 | 数値フォーマット |
| caffè latte | calf latte | 外来語 (TTS 音声の問題) |

**Whisper の数値フォーマット問題**: 音声で読み上げられた数値を数字に変換する傾向がある。talk_room のユースケースでは "twelve seventy-five" のような話し言葉表現を保持したいケースがあるため、これは欠点となりうる。

---

## 5. レイテンシ分析

### 5.1 Qwen3-ASR-0.6B (CPU)

| 音声長 | 平均レイテンシ | RTF | 備考 |
|--------|------------|-----|------|
| 短文 (1〜3s) | ~2s | <1.0x | EDGE-01a ("Yes.") = 1.6s |
| 中文 (3〜6s) | 3.5〜4.6s | 0.6〜1.2x | ほぼ全件 ≤5s |
| 長文 (>6s) | 9.3s | >1.0x | EDGE-01c (60語超) のみ 5s 超 |

**初回ロード時間**: ~7.3s (HF キャッシュから)
**ウォームアップ後**: 安定してリアルタイム以下

### 5.2 Whisper-medium (CPU)

| 音声長 | 平均レイテンシ |
|--------|------------|
| 全ケース | 9.0〜14.5s |

CPU モードでは全件 5s 目標を超過。GPU (cuDNN 環境) では改善が見込まれるが、本環境では利用不可。

---

## 6. モデルロード時間

| モデル | ロード時間 (キャッシュ) |
|--------|-----------------|
| Qwen3-ASR-0.6B | 7.3s |
| faster-whisper-medium | 7.1s |

---

## 7. 判断まとめ

| 評価軸 | Qwen3-ASR-0.6B | Whisper-medium |
|--------|---------------|---------------|
| 英語 WER | **3.6%** | 6.4% |
| CPU レイテンシ (平均) | **3.9s** | 10.8s |
| ≤5s 合格率 (英語) | **93%** | 0% |
| 数値フォーマット | 話し言葉保持 | 数字変換 |
| 日本語 (CPU) | TTS 品質問題で評価不能 | 同左 |
| talk_room 推奨 | **◎** | ✗ (CPU 速度不足) |

**結論**:
- **英語**: Qwen3-ASR-0.6B を推奨。Whisper より高精度かつ高速
- **日本語**: TTS 環境の問題により評価不能。ただし 0.6B はベースモデルであり、日本語専用モデル (`neosophie/Qwen3-ASR-1.7B-JA`) が本来の評価対象
- **Whisper-medium (CPU)**: 全件 5s 目標超過。CPU 環境での利用は非推奨

---

## 8. 未解決事項

### 8.1 日本語 TTS 問題

Kokoro TTS の日本語音素化不具合は STT 評価の前提を壊す。修正には以下が必要:
- phonemizer の日本語対応改善 (espeak-ng JA モジュールの確認)
- または、既存の日本語音声ファイルを使った評価方法への切り替え

### 8.2 Qwen3-ASR-1.7B-JA 未評価

EXEC-5-2 の計画では `neosophie/Qwen3-ASR-1.7B-JA` の評価予定だったが、以下の理由で実施未了:
- 日本語 TTS 品質問題により評価方法が確立できない
- 1.7B モデルは CPU での RTF が 0.6B より遅くなる見込み (EXEC-5-2 の懸念)
- モデルダウンロード: ~4GB (検討が必要)

---

## 9. 次フェーズへの引き継ぎ

1. **日本語 TTS 修正** (別タスク): phonemizer の JA 対応を修正、または実音声ファイルで STT を評価
2. **1.7B-JA 評価**: TTS 問題修正後に `neosophie/Qwen3-ASR-1.7B-JA` の日本語精度を測定
3. **talk_room 連携**: Qwen3-ASR-0.6B を talk_room の STT バックエンドとして設定する際の設定ガイド作成

---

## 参考

- EXEC-5-1 調査: [docs/reports/EXEC-5-1_qwen-asr-research.md](EXEC-5-1_qwen-asr-research.md)
- EXEC-5-2 セットアップ: [docs/reports/EXEC-5-2_qwen-asr-setup.md](EXEC-5-2_qwen-asr-setup.md)
- テストデータ定義: [docs/tests/stt_testdata.md](../tests/stt_testdata.md)
- Qwen3-ASR-0.6B: https://huggingface.co/Qwen/Qwen3-ASR-0.6B
