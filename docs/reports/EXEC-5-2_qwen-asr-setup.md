# EXEC-5-2: Qwen3-ASR ローカルセットアップ + CPU 推論検証

**実施日**: 2026-06-26  
**タスク**: EXEC-5-2  
**前提**: EXEC-5-1 にて Plan A (CT2変換) 不可 → Plan B (qwen-asr パッケージ) に変更済み

---

## 1. 変更概要

EXEC-5-1 の調査結果を受け、EXEC-5-2 の作業内容を以下に変更した:

| 項目 | 旧計画 (Plan A) | 新計画 (Plan B) |
|------|----------------|----------------|
| インストール | ct2-transformers-converter | qwen-asr PyPI パッケージ |
| モデル形式 | CTranslate2 (.bin) | HF transformers (bfloat16) |
| 推論ライブラリ | ctranslate2 / faster-whisper | Qwen3ASRModel.transcribe() |
| CT2 変換 | 必要 | **不要** |

---

## 2. パッケージインストール検証

### 2.1 インストール手順 (隔離 venv)

```bash
python3.12 -m venv qwen_asr_test_venv
./qwen_asr_test_venv/bin/pip install qwen-asr
```

**結果**: 正常インストール完了 (qwen-asr==0.0.6)

### 2.2 インストール済み主要パッケージ

| パッケージ | バージョン | 備考 |
|-----------|-----------|------|
| qwen-asr | 0.0.6 | 本体 |
| transformers | 4.57.6 | **固定バージョン** |
| accelerate | 1.12.0 | **固定バージョン** |
| torch | 2.12.1 | 非固定 (最新版が選ばれた) |
| qwen-omni-utils | 0.0.9 | 前処理ユーティリティ |
| nagisa | 0.2.11 | 日本語形態素解析 |
| soynlp | 0.0.493 | 韓国語 NLP |
| librosa | 0.11.0 | 音声処理 |
| av | 17.1.0 | (分離 venv) |

### 2.3 依存関係競合リスク (プロジェクトへの `uv add` 時)

| 競合点 | 詳細 | 解決見通し |
|--------|------|-----------|
| `av~=15.0` override | プロジェクトは av==15.1.0 固定 / 分離 env は 17.1.0 | **override で 15.x に固定可** |
| torch バージョン | プロジェクトロック: 2.8.0 / qwen-asr: 未固定 (2.12.1 取得) | 2.8.0 でも動作するか要確認 |
| transformers==4.57.6 | 現プロジェクトは transformers 未使用 | **新規追加で競合なし** |
| huggingface-hub | プロジェクト: >=0.33.4 / qwen-asr: 0.36.2 | **互換あり** |
| gradio | プロジェクト: >=5.49.1 / qwen-asr: 6.17.3 | メジャーバージョン差あり (6 vs 5) |

**結論**: 直接 `uv add qwen-asr` はリスクあり。EXEC-5-3 (executor 実装) 時点で依存関係を精査し、必要な最小パッケージのみ追加する方針を推奨。

---

## 3. CPU 推論動作確認

### 3.1 テスト環境

- OS: WSL2 (Linux 6.6.87.2)
- CPU: AMD Ryzen 5 5600X 6-Core (WSL2 ゲスト)
- メモリ: 利用可能 RAM (GPU 推論は VRAM 不足のため CPU のみ)
- モデル: `Qwen/Qwen3-ASR-0.6B` (bfloat16, ~1.8GB)
- 音声: pyannote サンプル音声 (英語会話, 16kHz, 16bit PCM)

### 3.2 モデルロード時間

| 状態 | ロード時間 |
|------|-----------|
| 初回 (HF からダウンロード込み) | **144.6s** |
| 2 回目以降 (HF キャッシュから) | **15.3s** |

初回はダウンロード (~1.8GB) を含むため遅い。2 回目以降は 15s 程度でロード完了。

### 3.3 推論レイテンシ

テスト音声の最初の 5s は無音 (RMS=0.0008)、5-30s に会話音声あり。

| 音声区間 | 長さ | 推論時間 | RTF | ≤音声長? | 文字起こし結果 |
|---------|-----|---------|-----|---------|---------------|
| 0-5s (ほぼ無音) | 5s | 3.57s | 0.71x | **PASS** | (空文字 - 無音) |
| 5-10s (会話) | 5s | 4.21s | 0.84x | **PASS** | "Hello. Hello. Oh hello! I didn't know you were there." |
| 10-15s (会話) | 5s | 6.85s | 1.37x | **FAIL** | "Neither did I. Okay, I thought you know I heard a beep..." |
| 0-30s (全体) | 30s | 26.33s | 0.88x | **PASS** | (正確な全文) |

### 3.4 推論の特性

- **初回推論 (ウォームアップ)**: 初回 call は JIT/初期化コストで非常に遅い (5s 音声で約 29s)。2 回目以降に比べて 6-7 倍遅い
- **RTF ばらつき**: 5s 区間で 0.71x〜1.37x と不安定。出力テキスト長に依存する (デコードは自己回帰生成のため)
- **30s 音声**: RTF 0.88x で安定。長い音声の方が固定オーバーヘッドが希釈される
- **目標 ≤1x RTF**: 5s 音声では不安定 (一部 FAIL)、30s 音声では安定して達成

### 3.5 文字起こし精度

英語音声に対して正確な文字起こしを確認 (無音区間は空文字を返す)。

---

## 4. EXEC-5-1 引き継ぎ事項との対照

| EXEC-5-1 要求事項 | 結果 |
|------------------|------|
| uv add qwen-asr インストール確認 | **確認済み** (隔離 venv で動作) |
| Qwen3-ASR-0.6B CPU 推論確認 | **確認済み** (正常動作) |
| Qwen3ASRModel.transcribe() 動作確認 | **確認済み** |
| レイテンシ計測 (5s 音声) | **計測完了** (3.57〜6.85s - 不安定) |
| Qwen3-ASR-1.7B-JA 確認 | **未実施** (0.6B の結果から EXEC-5-4 で精査) |

Qwen3-ASR-1.7B-JA については、0.6B でも 5s 音声で RTF がギリギリのため、CPU 環境では 1.7B モデルがさらに遅くなることが予想される。本格的なベンチマークは EXEC-5-4 に委ねる。

---

## 5. 判断まとめ

| 項目 | 結論 |
|------|------|
| qwen-asr パッケージ動作 | **正常** |
| CPU 推論可否 | **可能** |
| 5s 音声レイテンシ目標 (≤5s) | **不安定** (3.57〜6.85s、RTF 0.71〜1.37x) |
| 30s 音声レイテンシ | **概ね達成** (RTF 0.88x) |
| プロジェクトへの直接 uv add | **リスクあり** (av/gradio バージョン競合) |
| Executor 実装可否 | **可能** - EXEC-5-3 に進む |

---

## 6. 次フェーズ (EXEC-5-3) への引き継ぎ

1. **Executor 実装**: `src/speaches/executors/qwen_asr.py` を新規作成
2. **依存関係追加の方針**: `qwen-asr` パッケージを直接追加するのではなく、`transformers>=4.57.6`, `accelerate>=1.12.0`, `qwen-omni-utils` を個別追加し av/gradio の競合を回避する
3. **モデル対象**: まず `Qwen/Qwen3-ASR-0.6B` で動作確認後、日本語用 `neosophie/Qwen3-ASR-1.7B-JA` を追加サポート
4. **レイテンシ懸念**: 5s 音声で RTF が 1.37x になるケースがあるため、ストリーミング対応や長尺音声単位での処理検討が必要
5. **ウォームアップ**: サーバ起動時に warmup transcription を実行し、初回遅延を吸収する実装が必要

---

## 参考

- EXEC-5-1 レポート: [docs/reports/EXEC-5-1_qwen-asr-research.md](EXEC-5-1_qwen-asr-research.md)
- qwen-asr PyPI: https://pypi.org/project/qwen-asr/
- Qwen3-ASR-0.6B: https://huggingface.co/Qwen/Qwen3-ASR-0.6B
