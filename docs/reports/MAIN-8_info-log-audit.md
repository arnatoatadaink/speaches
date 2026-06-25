# MAIN-8: INFO ログ出力監査レポート

**日付**: 2026-06-25
**対象**: `src/speaches/` 全体の `logger.info()` / `logger.debug()` 出力
**動機**: ログにパラメータや内部状態が大量に流れ、アプリケーションの動作状況が把握しにくい

---

## 1. 根本原因: デフォルト log_level が `debug`

`config.py:148` で `log_level: str = "debug"` がデフォルトとなっている。
環境変数 `LOG_LEVEL` の上書きもなく、Dockerfile にも設定がないため、
**起動時から全 DEBUG ログが出力される**。

これが「パラメータが流れて状態が把握できない」問題の直接原因。

---

## 2. DEBUG レベルの問題ログ (ノイズ源)

### 2.1 Config 全体ダンプ
| ファイル | 行 | 内容 |
|---|---|---|
| `main.py:137` | `logger.debug(f"Config: {config}")` | Config オブジェクト全フィールド (API key 含む 30+ フィールド) を一括出力 |

**影響**: 起動時に巨大な 1 行ログが出る。SecretStr はマスクされるが、全設定が流れて可読性を破壊。

### 2.2 モデル管理の ref count 追跡
| ファイル | 行 | 内容 |
|---|---|---|
| `base_model_manager.py:102` | `logger.debug(f"Loading model {self.model_id}")` | ロード開始 |
| `base_model_manager.py:111` | `logger.debug(f"Model was set to expire in {self.expire_timer.interval}s, cancelling")` | タイマーキャンセル |
| `base_model_manager.py:113` | `logger.debug(f"Incremented ref count for {self.model_id}, {self.ref_count=}")` | リクエスト毎に出力 |
| `base_model_manager.py:118` | `logger.debug(f"Decremented ref count for {self.model_id}, {self.ref_count=}")` | リクエスト毎に出力 |
| `base_model_manager.py:121` | `logger.debug(f"Model {self.model_id} is idle, scheduling offload in {self.ttl}s")` | TTL スケジュール |
| `base_model_manager.py:168` | `logger.debug(f"{model_id} model already loaded")` | ロード済みモデルへのアクセス毎 |

**影響**: STT/TTS リクエスト毎に 2〜4 行の ref count ログが出る。高頻度アクセスでログが埋まる。

### 2.3 Realtime セッション設定ダンプ
| ファイル | 行 | 内容 |
|---|---|---|
| `session_event_router.py:60` | `logger.debug(f"Applying session configuration update: {session_update_dict}")` | セッション更新 dict |
| `session_event_router.py:61` | `logger.debug(f"Session configuration before update: {session_dict}")` | 更新前全体 |
| `session_event_router.py:63` | `logger.debug(f"Session configuration after update: {updated_session}")` | 更新後全体 |

**影響**: Realtime セッション更新毎に 3 行のオブジェクトダンプ。

### 2.4 オーディオデコード詳細
| ファイル | 行 | 内容 |
|---|---|---|
| `dependencies.py:89-91` | `logger.debug(f"Decoding audio file: ...")` | ファイル名・content_type・header・size |
| `dependencies.py:95` | `logger.debug(f"Detected {file.content_type}...")` | PCM 検出 |
| `dependencies.py:103` | `logger.debug(f"Decoded {audio.duration}s...")` | デコード時間・RTF |

**影響**: STT リクエスト毎に 2〜3 行。

### 2.5 HuggingFace モデルフィルタリング
| ファイル | 行 | 内容 |
|---|---|---|
| `hf_utils.py:31,41,48,51` | 各種 `logger.debug(...)` | モデル ID マッチング失敗理由 |
| `hf_utils.py:91` | `logger.debug(...)` | README.md 未キャッシュ |

**影響**: モデルリスト取得時に不一致モデル毎にログ出力。数十〜数百行になりうる。

### 2.6 VAD 推論タイミング
| ファイル | 行 | 内容 |
|---|---|---|
| `silero_vad_v5.py:138` | `logger.debug(...)` | VAD 推論時間 |
| `silero_vad_v5.py:307` | `logger.debug(...)` | VAD 処理時間 |

---

## 3. INFO レベルのログ一覧 (デフォルト想定時の出力)

### 3.1 起動時 (lifespan)
| ファイル | 行 | 内容 | 評価 |
|---|---|---|---|
| `registry.py:76` | `whisper.cpp ... is available, registering` | 有用 (executor 登録状況) |
| `registry.py:106` | `kokoro.cpp ... is available, registering` | 有用 |
| `main.py:97` | `Prefetching N model(s) from network` | 有用 |
| `main.py:100` | `Prefetching model: {model_id}` | 有用 |
| `main.py:107` | `Prefetch complete: {model_id} ({elapsed}s)` | 有用 |
| `main.py:119` | `Preloading {kind} model into memory: {model_id}` | 有用 |
| `main.py:124` | `Preloaded {kind} model: {model_id} ({elapsed}s)` | 有用 |
| `main.py:240` | Gradio UI URL 表示 | 有用 |
| `config_manager.py:145` | `Loaded config overrides from ...` | 有用 |
| `tracing.py:91` | `OpenTelemetry enabled: ...` | 有用 (設定時のみ) |

### 3.2 リクエスト処理時
| ファイル | 行 | 内容 | 評価 |
|---|---|---|---|
| `whisper.py:167-178` | CUDA VRAM チェック結果 | 有用 (初回のみ出れば理想) |
| `whisper.py:242-244` | `Transcribed Xs of audio in Ys` | 有用 (パフォーマンス) |
| `whisper_cpp.py:158-160` | 同上 (whisper.cpp) | 有用 |
| `kokoro.py:236` | `Generated audio for N characters in Xs` | 有用 |
| `kokoro_cpp.py:156-158` | 同上 (kokoro.cpp) | 有用 |
| `piper.py:203` | 同上 (piper) | 有用 |
| `input_audio_buffer.py:160` | `Transcription generation took Xs` | 有用 |

### 3.3 モデルライフサイクル
| ファイル | 行 | 内容 | 評価 |
|---|---|---|---|
| `base_model_manager.py:89` | `Model {id} unloaded` | 有用 |
| `base_model_manager.py:105` | `Model {id} loaded in Xs` | 有用 |
| `base_model_manager.py:125` | `Model {id} is idle, unloading immediately` | 有用 |
| `base_model_manager.py:128` | `Model {id} is idle, not unloading` | 冗長 (TTL=-1 設定時に毎リクエスト出力) |
| `pyannote_diarization.py:82,86` | diarization パイプラインロード | 有用 |
| `wespeaker_speaker_embedding.py:82` | speaker embedding ロード | 有用 |

### 3.4 ダウンロード追跡
| ファイル | 行 | 内容 | 評価 |
|---|---|---|---|
| `download_tracker.py:147` | `Download started: {model_id}` | 有用 |
| `download_tracker.py:161` | `Download completed: {model_id}` | 有用 |
| `download_tracker.py:175` | `Download failed: {model_id} - {error}` | 有用 |

### 3.5 Piper モデルレジストリ (list_remote_models)
| ファイル | 行 | 内容 | 評価 |
|---|---|---|---|
| `piper.py:83-84` | `Skipping (missing created_at/card_data): {model}` | 冗長 (モデルオブジェクト全体をダンプ) |
| `piper.py:93` | `Skipping (unexpected repo name shape): {model.id}` | 冗長 (debug 相当) |
| `piper.py:101` | `Skipping (unknown quality ...): {model.id}` | 冗長 (debug 相当) |
| `piper.py:107` | `Skipping (languages parsed=...): {model.id}` | 冗長 (debug 相当) |

**影響**: remote モデルリスト取得時にスキップされるモデル毎に INFO 出力。
HuggingFace 上のモデル数に比例して数十行のスキップログが出る。
**→ DEBUG に下げるべき**。

### 3.6 Realtime セッション
| ファイル | 行 | 内容 | 評価 |
|---|---|---|---|
| `session.py:38-40` | `Transcription-only mode: using ... for transcription, ... for conversation` | 有用 |
| `session.py:45-47` | `Conversation mode: using ... for conversation, ... for transcription` | 有用 |
| `pubsub.py:43` | `Subscriber removed` | 冗長 (context なし) |
| `pubsub.py:59` | `Subscriber for event type {event_type} removed` | 冗長 |

### 3.7 モデル削除
| ファイル | 行 | 内容 | 評価 |
|---|---|---|---|
| `hf_utils.py:196` | `Deleted '{path}' in Xs` | 有用 |

---

## 4. サードパーティライブラリのログ

`logger.py` で以下のライブラリを INFO にピン留めしている:

| ライブラリ | デフォルトの挙動 | 影響 |
|---|---|---|
| `httpx` | HTTP リクエスト毎にログ出力 | リクエスト量に比例してノイズ |
| `httpcore` | HTTP 接続プール管理ログ | 同上 |
| `aiortc` | WebRTC シグナリングログ | Realtime 使用時にノイズ |
| `aioice` | ICE 候補ログ | Realtime 使用時にノイズ |
| `PIL` | 画像処理ログ | 低頻度 |
| `numba.core` | JIT コンパイルログ | 初回のみ |
| `openai` | API コールログ | chat/realtime 使用時にノイズ |

**注意**: これらは `log_level=debug` 時に root logger 経由で DEBUG も出力される。
`logger.py` のピン留め設定は root が INFO 以上の場合にのみ効果がある。
つまりデフォルト (`debug`) では **これらのライブラリも DEBUG で出力される**。

---

## 5. 問題サマリと改善提案

### 問題 A: デフォルト log_level が debug
- **影響**: 最大。Config 全体ダンプ、ref count 追跡、セッション dict ダンプ、HF モデルフィルタリング詳細がすべて出力される
- **提案**: デフォルトを `info` に変更

### 問題 B: INFO レベルに debug 相当のログが混在
- `piper.py:83,93,101,107` — モデルスキップ理由は開発者向け → DEBUG に下げる
- `base_model_manager.py:128` — TTL=-1 時の「not unloading」は毎リクエスト出力 → DEBUG に下げる
- `pubsub.py:43,59` — コンテキストなしの「Subscriber removed」 → DEBUG に下げる

### 問題 C: INFO ログのフォーマット不統一
- `whisper.py:242-244` — 秒数が小数点以下 15 桁 (`time.perf_counter()` 生出力)
- `kokoro.py:236` — 同上
- `piper.py:203` — 同上
- `whisper_cpp.py:158-160`, `kokoro_cpp.py:156-158` は `:.2f` / `:.1f` で整形済み
- **提案**: 全箇所で `:.2f` に統一

### 問題 D: サードパーティログの制御不足
- `logger.py` のピン留めは root が DEBUG のとき無効化される
- httpx/aiortc/openai の DEBUG ログは大量
- **提案**: デフォルト `info` 化で自然に解決。加えて、`httpx`/`httpcore` は WARNING にピン留めする検討も有効

---

## 6. INFO 出力の理想像 (log_level=info 時)

```
起動:
  whisper.cpp (pywhispercpp) is available, registering whisper_cpp executor
  kokoro.cpp binary is available, registering kokoro_cpp executor
  Preloading STT model into memory: Systran/faster-whisper-large-v3
  Model Systran/faster-whisper-large-v3 loaded in 2.34s
  Preloaded STT model: Systran/faster-whisper-large-v3 (2.35s)
  To view the gradio web ui of speaches open your browser and visit: http://localhost:8004/

リクエスト処理:
  Transcribed 5.2 seconds of audio in 0.89 seconds
  Generated audio for 120 characters in 0.45s (kokoro.cpp)

モデルライフサイクル:
  Model hexgrad/Kokoro-82M loaded in 1.23s
  Model hexgrad/Kokoro-82M unloaded
```

上記は簡潔で、アプリケーションの状態を十分に把握できる。
