# STT/TTS/LANG モデルバックエンド設定 — 要件定義

## 1. 目的

STT / TTS / LANG の各タスクに対して、ローカル推論 (GPUauto/CUDA/ROCm/Vulkan/CPU) と外部API転送を
バックエンドとして選択可能にする。起動時の環境変数/CLI引数による初期設定に加え、
WebGUI から実行時に設定を変更できるようにする。

## 2. 要件一覧

### R1: バックエンドタイプ選択

各タスク (STT / TTS / LANG) に対して `local`（ローカル推論）または `api`（外部API転送）を選択可能にする。

- STT: デフォルト `local`
- TTS: デフォルト `local`
- LANG: デフォルト `api`

### R2: タスクごとのバックエンド設定フィールド

`Config` に `stt_backend` / `tts_backend` / `lang_backend` フィールドを追加する。

- 各フィールドは `backend` (local/api) の選択と、`local` 設定・`api` 設定を保持する
- `local` 設定: デバイス種別、モデルID
- `api` 設定: プロバイダー種別、base_url、api_key、model_id
- 環境変数によるネスト設定をサポートする（例: `STT_BACKEND__BACKEND=local`）

### R3: 既存 chat_completion 設定の統合

既存の `chat_completion_base_url` / `chat_completion_api_key` を `lang_backend.api` に統合する。

- 移行期間中は両方のフィールドを維持し、後方互換を保つ
- 最終的に旧フィールドを非推奨化・削除する

### R4: 実行時設定変更

起動後にバックエンド設定を変更できるようにする。

- 起動時: 環境変数から `Config` を構築（現行通り）
- 実行時変更: オーバーライド値を永続化ファイルに保存
- 設定読み出し: 環境変数ベース値とオーバーライド値のマージ結果を返す
- バックエンド変更時は対象タスクの ModelManager を再構築し、旧モデルをアンロードする

### R5: 設定変更 REST API

設定の取得・更新を行う REST API エンドポイントを提供する。

- `GET /v1/config` — 現在の有効設定を取得
- `PUT /v1/config/stt-backend` — STT バックエンド設定を更新
- `PUT /v1/config/tts-backend` — TTS バックエンド設定を更新
- `PUT /v1/config/lang-backend` — LANG バックエンド設定を更新

設定変更時の処理:
1. バリデーション（デバイス対応チェック等）
2. 永続化ファイルへの保存
3. 対象タスクの Executor 再構築
4. 旧モデルのアンロード
5. `backend=local` かつ未ダウンロードモデルの場合、ダウンロード開始

### R6: API バックエンド Executor

`backend=api` 選択時にリクエストを外部APIに転送する Executor を追加する。

- `ApiSttExecutor`: 外部 STT API（OpenAI Whisper API 互換）へリクエストを転送
- `ApiTtsExecutor`: 外部 TTS API（OpenAI TTS API 互換）へリクエストを転送

### R7: モデルダウンロード進捗表示

モデルダウンロード時の進捗をユーザーに通知する。

- CLI: tqdm 進捗バーの表示改善、ダウンロード開始/完了のリッチなログ出力
- WebGUI: SSE または WebSocket でダウンロード進捗をクライアントに通知し、進捗バーを表示

### R8: WebGUI「Settings」タブ

Gradio UI に設定変更用の「Settings」タブを追加する。

- STT Backend: local/api 切替、デバイス選択、モデル選択/ダウンロード、API設定
- TTS Backend: local/api 切替、デバイス選択、モデル選択/ダウンロード、API設定
- LANG Backend: API設定（base_url, api_key, model_id）
- 各セクションに「Apply」ボタン → 設定変更APIを呼び出し
- モデルダウンロード時は進捗バー表示

### R9: デバイス統一型

全タスク共通のデバイス種別型を定義し、`local` バックエンド設定で使用する。

- `auto` — 利用可能なGPUを自動検出し、最適なプロバイダーを選択する
- `cuda` — NVIDIA GPU (CUDA)
- `rocm` — AMD GPU (ROCm)
- `vulkan` — Vulkan 対応GPU
- `cpu` — CPU のみ

エンジンごとのデバイス対応制約:

| エンジン | auto | cuda | rocm | vulkan | cpu |
|----------|------|------|------|--------|-----|
| CTranslate2 (Whisper) | o | o | x | x | o |
| ONNX Runtime (Parakeet/Kokoro/Piper) | o | o | o | x (*1) | o |

- (*1) Vulkan は ONNX Runtime のメインラインプロバイダーではない。将来対応の可能性あり
- 非対応デバイスが指定された場合はバリデーションエラーとする

### R10: ExecutorRegistry の動的再構築

`ExecutorRegistry` をバックエンド設定に基づいて Executor を動的に構築・再構築可能にする。

- 設定変更時にキャッシュをクリアし、対象タスクの Executor のみ再構築する
- 再構築中も他タスクのリクエスト処理に影響を与えない

## 3. 未決定事項

- 設定オーバーライドの永続化先パス
- `auto` 検出ロジック: CUDA → ROCm → Vulkan → CPU のフォールバック順序
- `rocm` 指定時の `onnxruntime-rocm` パッケージ自動検出 vs 明示的設定
- `vulkan` 対応の実現可能性とタイムライン
- Whisper の ROCm 対応が必要な場合の ONNX ベースエンジンへの切替
- 複数GPU環境でのデバイスインデックス指定の扱い
- API バックエンド使用時のストリーミング対応レベル
