# STT/TTS/LANG モデルバックエンド設定 設計書

## 1. 概要

STT (Speech-to-Text)、TTS (Text-to-Speech)、LANG (Language Model) の各モデルに対して、
起動オプション (環境変数/CLI引数) から GPU (ローカル推論) または API (外部プロバイダー) を
バックエンドとして選択可能にする。また、WebGUI から実行時に設定を変更できるようにする。

## 2. 現状の実装分析

### 2.1 STT (Whisper / Parakeet)
- **現在**: ローカルGPU推論のみ
- **エンジン**: Whisper = CTranslate2, Parakeet = ONNX Runtime
- **デバイス設定**: `WhisperConfig.inference_device` = `Literal["cpu", "cuda", "auto"]`
- **ONNX設定**: `OrtOptions` で ExecutionProvider を制御
- **モデル管理**: `WhisperModelManager` / `ParakeetModelManager` が `BaseModelManager` を継承
- **API経路なし**: 外部STT API (OpenAI Whisper API等) への転送機能は未実装

### 2.2 TTS (Kokoro / Piper)
- **現在**: ローカルGPU推論のみ
- **エンジン**: ONNX Runtime (両方)
- **デバイス設定**: `OrtOptions` で ExecutionProvider を制御
- **モデル管理**: `KokoroModelManager` / `PiperModelManager` が `BaseModelManager` を継承
- **API経路なし**: 外部TTS API への転送機能は未実装

### 2.3 LANG (Chat Completion)
- **現在**: APIプロキシのみ
- **設定**: `chat_completion_base_url` + `chat_completion_api_key`
- **実装**: `routers/chat.py` が OpenAI SDK 経由で外部API (Ollama等) に転送
- **ローカルモデル推論なし**: プロセス内LLM実行は対象外 (ローカルAPI連携で対応)

### 2.4 デバイス対応マトリクス

| タスク | エンジン | CPU | CUDA | ROCm | Vulkan |
|--------|----------|-----|------|------|--------|
| STT (Whisper) | CTranslate2 | o | o | x (*1) | x |
| STT (Parakeet) | ONNX Runtime | o | o | o (*2) | x (*3) |
| TTS (Kokoro) | ONNX Runtime | o | o | o (*2) | x (*3) |
| TTS (Piper) | ONNX Runtime | o | o | o (*2) | x (*3) |

- (*1) CTranslate2 は ROCm 非サポート。ROCm STT が必要な場合は ONNX ベースのエンジンが必要
- (*2) `onnxruntime-rocm` パッケージが必要。`ROCMExecutionProvider` として利用
- (*3) Vulkan は ONNX Runtime のメインラインプロバイダーではない。将来対応の可能性あり

## 3. 設計

### 3.1 バックエンドタイプ定義

各タスク (STT/TTS/LANG) に対して `local` (GPU/CPUローカル推論) または `api` (外部API転送) を選択する。

```python
type BackendType = Literal["local", "api"]
type DeviceType = Literal["cpu", "cuda", "auto"]

class LocalBackendConfig(BaseModel):
    device: DeviceType = "auto"
    model_id: str | None = None  # HuggingFace model ID

class ApiBackendConfig(BaseModel):
    provider: str = "openai"  # openai, azure, custom
    base_url: str = ""
    api_key: SecretStr = SecretStr("cant-be-empty")
    model_id: str = ""

class TaskBackendConfig(BaseModel):
    backend: BackendType = "local"
    local: LocalBackendConfig = LocalBackendConfig()
    api: ApiBackendConfig = ApiBackendConfig()
```

### 3.2 Config 拡張

```python
class Config(BaseSettings):
    # 既存フィールド (維持)
    whisper: WhisperConfig = WhisperConfig()
    unstable_ort_opts: OrtOptions = OrtOptions()

    # 新規: タスクごとのバックエンド設定
    stt_backend: TaskBackendConfig = TaskBackendConfig(backend="local")
    tts_backend: TaskBackendConfig = TaskBackendConfig(backend="local")
    lang_backend: TaskBackendConfig = TaskBackendConfig(
        backend="api",
        api=ApiBackendConfig(
            base_url="http://localhost:11434/v1",
            model_id="",
        ),
    )

    # 既存の chat_completion_base_url / chat_completion_api_key は
    # lang_backend.api に統合 (後方互換のため一時的に両方維持)
```

環境変数マッピング例:
```
STT_BACKEND__BACKEND=local
STT_BACKEND__LOCAL__DEVICE=cuda
STT_BACKEND__LOCAL__MODEL_ID=Systran/faster-whisper-large-v3
TTS_BACKEND__BACKEND=api
TTS_BACKEND__API__BASE_URL=https://api.openai.com/v1
TTS_BACKEND__API__API_KEY=sk-xxx
TTS_BACKEND__API__MODEL_ID=tts-1
LANG_BACKEND__API__BASE_URL=http://localhost:11434/v1
```

### 3.3 実行時設定変更メカニズム

#### 3.3.1 問題点
現在の設定は `@lru_cache` でシングルトン化されており、実行時変更不可:
- `get_config()` -> `Config()` (env から1回だけ読み込み)
- `get_executor_registry()` -> `ExecutorRegistry(config)` (1回だけ構築)

#### 3.3.2 解決策: 設定オーバーライドレイヤー

```
[環境変数] -> Config (起動時デフォルト)
                |
[永続化ファイル (config_overrides.json)] -> 実行時オーバーライド
                |
[有効設定] = マージ結果
```

- 起動時: 環境変数から `Config` を構築 (現行通り)
- 実行時変更: `config_overrides.json` にオーバーライド値を保存
- 設定読み出し: 環境変数ベースの値 + オーバーライド値をマージ
- モデル再ロード: バックエンド変更時は対象タスクの `ModelManager` を再構築し、
  既存の `SelfDisposingModel` をアンロード

#### 3.3.3 設定変更API

```
GET  /v1/config                     # 現在の有効設定を取得
PUT  /v1/config/stt-backend         # STTバックエンド設定を更新
PUT  /v1/config/tts-backend         # TTSバックエンド設定を更新
PUT  /v1/config/lang-backend        # LANGバックエンド設定を更新
```

設定変更時の処理フロー:
1. バリデーション (デバイス対応チェック等)
2. `config_overrides.json` に永続化
3. 対象タスクの Executor を再構築
4. 旧モデルをアンロード
5. `backend=local` かつ `model_id` 指定ありの場合、モデルダウンロード (未ダウンロードなら)

### 3.4 モデルダウンロード進捗表示

#### 3.4.1 CLI (uvicornコンソール) での進捗表示
`huggingface_hub.snapshot_download` は内部で `tqdm` を使用しているが、
現在の `lifespan` 関数はログメッセージのみ出力。

対応:
- `HF_HUB_ENABLE_HF_TRANSFER=1` 設定時でも tqdm が表示されるよう確認
- `logging` レベルが `INFO` 以上でも進捗バーが表示されるよう、tqdm の出力先を調整
- ダウンロード開始/完了のログをリッチにする (モデルサイズ、推定時間等)

#### 3.4.2 WebGUI でのダウンロード進捗
設定変更APIでモデルダウンロードが発生する場合:
- WebSocket or SSE でダウンロード進捗をクライアントに通知
- Gradio UI 上で進捗バー表示

### 3.5 STT/TTS の API バックエンド実装

`backend=api` 選択時、リクエストを外部APIに転送する Executor を追加:

```python
class ApiSttExecutor:
    """外部 STT API (OpenAI Whisper API互換) にリクエストを転送"""
    def __init__(self, config: ApiBackendConfig): ...
    def handle_transcription_request(self, request) -> ...: ...

class ApiTtsExecutor:
    """外部 TTS API (OpenAI TTS API互換) にリクエストを転送"""
    def __init__(self, config: ApiBackendConfig): ...
    def handle_speech_request(self, request) -> ...: ...
```

### 3.6 WebGUI 設定タブ

Gradio UI に「Settings」タブを追加:

- **STT Backend**: local/api切替、デバイス選択、モデル選択/ダウンロード、API設定
- **TTS Backend**: local/api切替、デバイス選択、モデル選択/ダウンロード、API設定
- **LANG Backend**: API設定 (base_url, api_key, model_id)
- 各セクションに「Apply」ボタン -> 設定変更APIを呼び出し
- モデルダウンロード時は進捗バー表示

## 4. 実装フェーズ

### Phase 1: Config 拡張と基盤
1. `TaskBackendConfig` 等の型定義追加
2. `Config` に `stt_backend`, `tts_backend`, `lang_backend` フィールド追加
3. 既存の `chat_completion_base_url` / `chat_completion_api_key` との後方互換
4. 設定オーバーライド永続化レイヤー (`config_overrides.json`)

### Phase 2: ExecutorRegistry のリファクタリング
5. `ExecutorRegistry` をバックエンド設定に基づいて Executor を動的に構築するよう変更
6. 実行時 Executor 再構築メカニズムの実装
7. `lru_cache` 依存の見直し (設定変更時にキャッシュクリア可能に)

### Phase 3: API バックエンド Executor
8. `ApiSttExecutor` の実装 (OpenAI Whisper API互換エンドポイントへの転送)
9. `ApiTtsExecutor` の実装 (OpenAI TTS API互換エンドポイントへの転送)
10. LANG バックエンドの `lang_backend` 統合 (既存 chat_completion 設定の移行)

### Phase 4: モデルダウンロード進捗
11. CLI/uvicornコンソールでの tqdm 進捗表示の改善
12. ダウンロード進捗API (SSE/WebSocket)
13. WebGUI 進捗バー対応

### Phase 5: 設定変更API & WebGUI
14. `GET/PUT /v1/config/*` エンドポイント実装
15. 設定変更時のモデルアンロード/再ロード処理
16. Gradio「Settings」タブの実装
17. 設定変更のバリデーション (デバイス対応チェック等)

### Phase 6: テストとドキュメント
18. 単体テスト (設定変更、バックエンド切替、進捗表示)
19. 結合テスト (WebGUI からの設定変更 -> モデル再ロード)
20. ドキュメント更新

## 5. 未決定事項

- [ ] 設定オーバーライドの永続化先: `config_overrides.json` のパス (HF_HUB_CACHE 内? アプリデータディレクトリ?)
- [ ] ROCm対応: `onnxruntime-rocm` パッケージの自動検出 vs 明示的設定
- [ ] Whisper の ROCm 対応が必要な場合、ONNX ベースの Whisper エンジンへの切替が必要
- [ ] 複数GPU環境でのデバイスインデックス指定の扱い
- [ ] API バックエンド使用時のストリーミング対応レベル
