# モデル管理アーキテクチャ — 既存設計ドキュメント

> 作成日: 2026-06-23
> 対象コミット: 993994f (master)

## 1. 全体構造

speaches は STT/TTS/VAD 等のモデルを **オンデマンド遅延ロード + TTL 自動アンロード** で管理する。
起動時に全モデルをメモリに載せるのではなく、API リクエストで指定された `model` パラメータに基づいて
必要なモデルを動的にロードし、一定時間未使用であれば自動的にアンロードする。

同一エンジン内で **複数モデルの同時ロード (N:N)** が可能。

```
ExecutorRegistry          ← アプリケーション全体で1つ (lru_cache シングルトン)
├── Executor[whisper]     ← STT: faster-whisper (CTranslate2)
├── Executor[parakeet]    ← STT: NVIDIA NeMo Conformer TDT (ONNX)
├── Executor[piper]       ← TTS: Piper (ONNX)
├── Executor[kokoro]      ← TTS: Kokoro (ONNX)
├── Executor[wespeaker]   ← Speaker Embedding: pyannote/wespeaker (PyTorch)
├── Executor[pyannote]    ← Speaker Diarization: pyannote (PyTorch)
└── Executor[vad]         ← VAD: Silero VAD v5 (ONNX)
```

各 `Executor` は以下の2コンポーネントを持つ:

| コンポーネント | 役割 |
|----------------|------|
| `ModelRegistry` | HuggingFace Hub からのモデル一覧取得・ローカルキャッシュ走査・ファイルダウンロード |
| `ModelManager` (extends `BaseModelManager`) | モデルのロード・アンロード・推論ハンドラの提供 |

## 2. モデルのライフサイクル

```
[リクエスト受信]
    │
    ▼
find_executor_for_model_or_raise()
    │  ModelCard メタデータ (library_name, task, tags) でマッチする Executor を特定
    ▼
ModelManager.load_model(model_id)
    │  OrderedDict に既にあれば既存の SelfDisposingModel を返す
    │  なければ新規作成 (この時点ではメモリ未ロード)
    ▼
SelfDisposingModel.__enter__()     ← with 文で使用
    │  model が None なら _load_fn() を呼んで実際にメモリロード
    │  ref_count をインクリメント
    │  expire_timer があればキャンセル
    ▼
[推論実行]
    ▼
SelfDisposingModel.__exit__()
    │  ref_count をデクリメント
    │  ref_count == 0 の場合:
    │    ttl > 0  → threading.Timer で ttl 秒後に unload() をスケジュール
    │    ttl == 0 → 即座に unload()
    │    ttl < 0  → アンロードしない (常駐)
    ▼
unload()  (タイマー発火時)
    │  model = None, gc.collect()
    │  loaded_models から削除
    ▼
[メモリ解放完了]
```

## 3. Executor 一覧と対応タスク

### 3.1 STT (Speech-to-Text)

| Executor | バックエンド | ライブラリ | タスク | 対応機能 |
|----------|------------|-----------|--------|---------|
| `whisper` | faster-whisper | CTranslate2 | `automatic-speech-recognition` | transcription, translation, streaming |
| `parakeet` | onnx_asr (NeMo Conformer TDT) | ONNX Runtime | `automatic-speech-recognition` | transcription のみ (streaming 非対応) |

### 3.2 TTS (Text-to-Speech)

| Executor | バックエンド | ライブラリ | タスク |
|----------|------------|-----------|--------|
| `piper` | Piper | ONNX Runtime | `text-to-speech` |
| `kokoro` | Kokoro | ONNX Runtime | `text-to-speech` |

### 3.3 その他

| Executor | バックエンド | ライブラリ | タスク |
|----------|------------|-----------|--------|
| `vad` | Silero VAD v5 | ONNX Runtime | `voice-activity-detection` |
| `wespeaker-speaker-embedding` | pyannote/wespeaker | PyTorch | `speaker-embedding` |
| `pyannote-diarization` | pyannote.audio | PyTorch | `speaker-diarization` |

## 4. モデル選択メカニズム

### 4.1 Executor の振り分け

API リクエストの `model` パラメータ → `find_executor_for_model_or_raise()` が候補 Executor 群を走査。

各 Executor は `HfModelFilter` を持ち、ローカルキャッシュ内の `README.md` (ModelCard) のメタデータで判定:

| Executor | library_name | task | tags | model_name |
|----------|-------------|------|------|------------|
| whisper | `ctranslate2` | `automatic-speech-recognition` | — | — |
| parakeet | — | `automatic-speech-recognition` | — | `istupakov/parakeet-tdt` |
| piper | `onnx` | `text-to-speech` | `speaches`, `piper` | — |
| kokoro | `onnx` | `text-to-speech` | `speaches`, `kokoro` | — |
| vad | `onnx` | `voice-activity-detection` | — | — |
| wespeaker | — | — | — | `wespeaker-voxceleb-resnet34-LM` |
| pyannote | — | `speaker-diarization` | `pyannote` | — |

### 4.2 モデルエイリアス

`model_aliases.json` ファイルにより、リクエスト中のモデル ID を別の ID にマッピングできる。
`ModelId` 型の `BeforeValidator` で自動解決される。

## 5. 環境変数一覧

`Config` クラスは `pydantic_settings.BaseSettings` を継承しており、
全フィールドが大文字の環境変数で設定可能。ネストは `__` (ダブルアンダースコア) 区切り。

### 5.1 トップレベル設定

| 環境変数 | フィールド | 型 | デフォルト | 説明 |
|----------|----------|-----|----------|------|
| `STT_MODEL_TTL` | `stt_model_ttl` | `int` (≥ -1) | `300` | STT モデルの最終使用からアンロードまでの秒数。-1=常駐, 0=即アンロード |
| `TTS_MODEL_TTL` | `tts_model_ttl` | `int` (≥ -1) | `300` | TTS モデルの最終使用からアンロードまでの秒数。-1=常駐, 0=即アンロード |
| `VAD_MODEL_TTL` | `vad_model_ttl` | `int` (≥ -1) | `-1` | VAD モデルの TTL。デフォルトは常駐 |
| `API_KEY` | `api_key` | `SecretStr \| None` | `None` | API キー。設定時は全リクエストで Bearer 認証必須 |
| `LOG_LEVEL` | `log_level` | `str` | `"debug"` | ログレベル (`debug`, `info`, `warning`, `error`, `critical`) |
| `UVICORN_HOST` | `host` | `str` | `"0.0.0.0"` | サーバーバインドホスト (alias: `UVICORN_HOST`) |
| `UVICORN_PORT` | `port` | `int` | `8000` | サーバーバインドポート (alias: `UVICORN_PORT`) |
| `ALLOW_ORIGINS` | `allow_origins` | `list[str] \| None` | `None` | CORS 許可オリジン。JSON 配列形式で指定 |
| `ENABLE_UI` | `enable_ui` | `bool` | `True` | Gradio UI の有効/無効 |
| `LOOPBACK_HOST_URL` | `loopback_host_url` | `str \| None` | `None` | Gradio が API サーバーに接続する際の URL |
| `CHAT_COMPLETION_BASE_URL` | `chat_completion_base_url` | `str` | `"http://localhost:11434/v1"` | Chat Completion プロキシ先 URL |
| `CHAT_COMPLETION_API_KEY` | `chat_completion_api_key` | `SecretStr` | `"cant-be-empty"` | Chat Completion プロキシ先 API キー |
| `PREFETCH_MODELS` | `prefetch_models` | `list[str]` | `[]` | 起動時に HF Hub からダウンロードするモデル ID リスト (ネットワーク必要) |
| `STT_MODEL_PRELOAD` | `stt_model_preload` | `str \| None` | `None` | 起動時にローカルからメモリロードする STT モデル ID (ネットワーク不要) |
| `TTS_MODEL_PRELOAD` | `tts_model_preload` | `str \| None` | `None` | 起動時にローカルからメモリロードする TTS モデル ID (ネットワーク不要) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `otel_exporter_otlp_endpoint` | `str \| None` | `None` | OpenTelemetry OTLP エクスポーター エンドポイント |
| `OTEL_SERVICE_NAME` | `otel_service_name` | `str` | `"speaches"` | OpenTelemetry サービス名 |

### 5.2 Whisper 設定 (`WHISPER__` プレフィックス)

| 環境変数 | フィールド | 型 | デフォルト | 説明 |
|----------|----------|-----|----------|------|
| `WHISPER__INFERENCE_DEVICE` | `whisper.inference_device` | `"cpu" \| "cuda" \| "auto"` | `"auto"` | 推論デバイス |
| `WHISPER__DEVICE_INDEX` | `whisper.device_index` | `int \| list[int]` | `0` | GPU デバイスインデックス (複数 GPU 指定可能) |
| `WHISPER__COMPUTE_TYPE` | `whisper.compute_type` | `Quantization` | `"default"` | 量子化タイプ |
| `WHISPER__CPU_THREADS` | `whisper.cpu_threads` | `int` | `0` | CPU スレッド数 (0=自動) |
| `WHISPER__NUM_WORKERS` | `whisper.num_workers` | `int` | `1` | ワーカー数 |

`Quantization` の選択肢:
`int8`, `int8_float16`, `int8_bfloat16`, `int8_float32`, `int16`, `float16`, `bfloat16`, `float32`, `default`

### 5.3 ONNX Runtime 設定 (`UNSTABLE_ORT_OPTS__` プレフィックス)

Parakeet, Piper, Kokoro, Silero VAD で共有される。

| 環境変数 | フィールド | 型 | デフォルト | 説明 |
|----------|----------|-----|----------|------|
| `UNSTABLE_ORT_OPTS__EXCLUDE_PROVIDERS` | `unstable_ort_opts.exclude_providers` | `list[str]` | `["TensorrtExecutionProvider"]` | 除外する ORT プロバイダー |
| `UNSTABLE_ORT_OPTS__PROVIDER_PRIORITY` | `unstable_ort_opts.provider_priority` | `dict[str, int]` | `{"CUDAExecutionProvider": 100}` | プロバイダーの優先度 (値が大きいほど優先) |
| `UNSTABLE_ORT_OPTS__PROVIDER_OPTS` | `unstable_ort_opts.provider_opts` | `dict[str, dict[str, Any]]` | `{}` | プロバイダー固有オプション |

### 5.4 HuggingFace 関連 (speaches 外・ランタイム環境変数)

| 環境変数 | 説明 |
|----------|------|
| `HF_HUB_CACHE` | HuggingFace Hub のキャッシュディレクトリパス |
| `HF_TOKEN` | HuggingFace Hub 認証トークン (gated model のダウンロードに必要) |

## 6. デバイス指定の仕組みと粒度

### 6.1 エンジン別デバイス制御の対比

| エンジン | ランタイム | デバイス指定方法 | 粒度 |
|----------|----------|----------------|------|
| **Whisper** | CTranslate2 | `WHISPER__INFERENCE_DEVICE` + `WHISPER__DEVICE_INDEX` | モデル単位ではなく **Whisper エンジン全体で1設定**。`device_index` で特定 GPU やマルチ GPU を指定可能 |
| **Parakeet** | ONNX Runtime | `UNSTABLE_ORT_OPTS__*` (プロバイダー制御) | **ORT エンジン全体で1設定**。CUDA/CPU はプロバイダーの include/exclude で切替 |
| **Piper** | ONNX Runtime | `UNSTABLE_ORT_OPTS__*` (同上) | Parakeet と **同一設定を共有** |
| **Kokoro** | ONNX Runtime | `UNSTABLE_ORT_OPTS__*` (同上) | Parakeet/Piper と **同一設定を共有** |
| **Silero VAD** | ONNX Runtime | `UNSTABLE_ORT_OPTS__*` (同上) | 同上、**同一設定を共有** |
| **Wespeaker** | PyTorch | ハードコード: `torch.cuda.is_available()` → CUDA | **設定不可**。CUDA があれば自動で GPU 使用 |
| **Pyannote** | PyTorch | ハードコード: `torch.cuda.is_available()` → CUDA | **設定不可**。Wespeaker と同様 |

### 6.2 Whisper (CTranslate2) のデバイス制御

```
WHISPER__INFERENCE_DEVICE = "auto" | "cpu" | "cuda"
WHISPER__DEVICE_INDEX     = 0                        # 単一 GPU
WHISPER__DEVICE_INDEX     = [0, 1]                   # マルチ GPU (JSON 配列)
```

- `"auto"`: CTranslate2 が CUDA 利用可否を自動判定
- `device_index`: GPU を番号で指定。`list[int]` でマルチ GPU に対応
- `compute_type`: 量子化による VRAM 使用量の制御 (`float16`, `int8` 等)
- **制限**: Whisper エンジン全体で1つの設定。モデルごとに異なるデバイスを割り当てることはできない

### 6.3 ONNX Runtime 系 (Parakeet, Piper, Kokoro, VAD) のデバイス制御

```
UNSTABLE_ORT_OPTS__EXCLUDE_PROVIDERS='["TensorrtExecutionProvider"]'
UNSTABLE_ORT_OPTS__PROVIDER_PRIORITY='{"CUDAExecutionProvider": 100}'
UNSTABLE_ORT_OPTS__PROVIDER_OPTS='{"CUDAExecutionProvider": {"device_id": "0"}}'
```

- プロバイダーの include/exclude/priority でデバイス種別を制御
- `provider_opts` でプロバイダー固有オプション (GPU ID 等) を渡せる
- **制限**: `OrtOptions` は `Config` に1つだけ存在し、4つの ONNX Runtime 系 Executor が全て共有。個別 Executor ごとの設定は不可

### 6.4 PyTorch 系 (Wespeaker, Pyannote) のデバイス制御

```python
# wespeaker_speaker_embedding.py:82-83
if torch.cuda.is_available():
    model.to(torch.device("cuda"))

# pyannote_diarization.py:82-84
if torch.cuda.is_available():
    pipeline.to(torch.device("cuda"))
```

- デバイス指定の環境変数やコンフィグは **存在しない**
- CUDA が利用可能であれば自動的に GPU を使用、なければ CPU
- 特定 GPU デバイスの選択は `CUDA_VISIBLE_DEVICES` 環境変数 (PyTorch 側) で間接制御するしかない

### 6.5 まとめ: デバイス制御の粒度

```
              設定可能  モデル単位  Executor単位  エンジン全体
Whisper          ✓          ✗            ✗            ✓
ONNX Runtime系   ✓          ✗            ✗            ✓ (4 Executor 共有)
PyTorch系        ✗          ✗            ✗            ─ (自動判定のみ)
```

**現状の制限**: デバイスの割り当てはエンジン種別単位かそれ以上の粒度でしか制御できない。
個別モデルや個別 Executor への異なるデバイス割り当ては、現在のアーキテクチャではサポートされていない。

## 7. TTL 設定とメモリ管理

| 対象 | 設定 | デフォルト | 適用先 Executor |
|------|------|----------|----------------|
| STT | `STT_MODEL_TTL` | 300秒 | whisper, parakeet |
| TTS | `TTS_MODEL_TTL` | 300秒 | piper, kokoro |
| VAD | `VAD_MODEL_TTL` | -1 (常駐) | vad |
| Speaker Embedding | ハードコード | 0 (即アンロード) | wespeaker |
| Diarization | ハードコード | -1 (常駐) | pyannote |

**注意**: wespeaker と pyannote の TTL はハードコードされており、環境変数で変更できない。

## 8. モデルの事前取得 (Prefetch) とプリロード (Preload)

起動時のモデル準備は **prefetch** と **preload** の2段階に分離されている。

### 8.1 Prefetch (ネットワークからのダウンロード)

`PREFETCH_MODELS` 環境変数で指定されたモデルは起動時に HuggingFace Hub から
ダウンロードされる。ローカルに既に存在するモデルはスキップされる。
ネットワークアクセスが発生するため、初回セットアップ時に使用する。

```bash
PREFETCH_MODELS='["Systran/faster-whisper-large-v3", "hexgrad/Kokoro-82M"]'
```

### 8.2 Preload (ローカルからメモリロード)

`STT_MODEL_PRELOAD` / `TTS_MODEL_PRELOAD` 環境変数で指定されたモデルは
起動時に **ローカルファイルからメモリにロード** される。
ネットワークアクセスは一切行わない。モデルがローカルに存在しない場合は
警告ログを出力してスキップする。

ref_count を操作しないため、TTL=0 でも即アンロードされない。
最初のリクエスト完了後は通常の TTL ベースのライフサイクル管理に従う。

Executor の走査は STT/TTS 種別で限定される (全 executor を走査しない)。

### 8.3 lifespan() の処理順序

```
1. prefetch_models  → HF Hub からダウンロード (初回のみ実質動作)
2. stt_model_preload → ローカルからメモリロード (STT executor のみ走査)
3. tts_model_preload → ローカルからメモリロード (TTS executor のみ走査)
```

prefetch → preload の順序により、初回起動でも prefetch でダウンロード完了後に
preload でメモリロードされる。
