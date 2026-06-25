# MAIN-6 設計メモ: prefetch / preload 命名分離と繰り返しロード問題

**日付**: 2026-06-25
**関連**: MAIN-2 コードレビュー (docs/reports/MAIN-2_preload-code-review.md)

---

## 1. 問題の整理

### 現状の挙動

`preload_model_by_id` / `download_model_by_id` は `list_remote_models()` (HuggingFace Hub API) でモデルIDを検索してからダウンロード+ロードを行う。

- 初回起動: モデルがローカルに存在しない → ネットワーク列挙 → ダウンロード → メモリロード (正常)
- **2回目以降の起動**: モデルが既にローカルに存在する → **それでもネットワーク列挙が走る** → ダウンロードは `download_model_files_if_not_exist` でスキップされるが、ネットワークAPIコールは毎回発生 → 起動遅延/タイムアウト/オフライン起動不可

### 根本原因

2つの異なる目的の操作が区別されていない:

1. **ネットワークからのモデルファイル取得** (初回セットアップ)
2. **ローカルファイルのメモリへの展開** (毎回の起動高速化)

---

## 2. 命名方針

| 目的 | 命名 | 型 | 説明 |
|------|------|-----|------|
| 初回DL (ネットワーク) | `prefetch_models` | `list[str]` | HF Hub からモデルファイルを事前ダウンロード。初回セットアップ用。複数モデル指定可 |
| メモリロード (ローカル) | `stt_model_preload` / `tts_model_preload` | `str \| None` | ローカルに存在するモデルをメモリに展開。毎回の起動高速化用。STT/TTS 各1モデル |

### 命名の根拠

- **prefetch**: キャッシュ/CDN 文脈で「事前にリモートから取得」を意味する。ネットワークアクセスを暗示
- **preload**: 「事前にメモリに読み込む」を意味する。ローカルファイル操作を暗示
- `predownload` は `download` と冗長で、既存の `download_model_by_id` と語感が被るため不採用

### 環境変数

```
# 初回セットアップ用 (ネットワーク)
PREFETCH_MODELS='["Systran/faster-whisper-large-v3", "hexgrad/Kokoro-82M"]'

# 毎回の起動高速化用 (ローカル)
STT_MODEL_PRELOAD=Systran/faster-whisper-large-v3
TTS_MODEL_PRELOAD=hexgrad/Kokoro-82M
```

---

## 3. 実装方針

### prefetch_models (ネットワークDL)

- 旧 `preload_models` の挙動を引き継ぐ (DLのみ、メモリロードなし)
- `list_remote_models()` によるネットワーク列挙 + `download_model_files_if_not_exist` は現行通り
- ローカルに既に存在する場合はスキップ (現行の `download_model_files_if_not_exist` がこれを行う)

### stt_model_preload / tts_model_preload (メモリロード)

- **ネットワークアクセスを一切行わない**
- `list_local_models()` / `get_model_repo_path()` でローカル存在を確認
- 存在すれば直接 `preload_model()` でメモリにロード
- 存在しなければ警告ログを出力してスキップ (ダウンロードは行わない)
- executor 走査を STT/TTS 種別で限定 (MAIN-7)

### lifespan() の処理順序

```
1. prefetch_models → ネットワークDL (初回のみ実質動作)
2. stt_model_preload → ローカルからメモリロード
3. tts_model_preload → ローカルからメモリロード
```

prefetch → preload の順序により、初回起動でも prefetch で DL 完了後に preload でメモリロードされる。
