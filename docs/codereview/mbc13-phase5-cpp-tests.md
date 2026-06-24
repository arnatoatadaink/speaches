# MBC-13 Phase 5: C++ エンジン統合・テストレビュー

**レビュー対象**: whisper.cpp / kokoro.cpp スキャフォールドの設計妥当性、グレースフルデグレード、未検証事項の残存リスク、テストカバレッジの網羅性  
**対象ファイル**: `src/speaches/executors/whisper_cpp.py`, `src/speaches/executors/kokoro_cpp.py`, `src/speaches/executors/shared/registry.py`, `src/speaches/config.py` (WhisperCppConfig, KokoroCppConfig)  
**日付**: 2026-06-24  

---

## 1. グレースフルデグレード (ポジティブ所見)

### GD-1: 条件付き登録が正しく機能する [OK]

| 項目 | 内容 |
|------|------|
| ファイル | `registry.py:75-87`, `registry.py:105-117` |
| 評価 | 適切 |

`is_whisper_cpp_available()` (`whisper_cpp.py:52-58`) は `pywhispercpp.model` の import を試行し、`is_kokoro_cpp_available()` (`kokoro_cpp.py:49-50`) は `shutil.which(TTS_CPP_BINARY)` でバイナリ存在を確認する。いずれも `ExecutorRegistry._build_stt_executors()` / `_build_tts_executors()` 内で呼ばれ、利用不可能な場合はログ出力のみで executor リストから除外される。

`rebuild_stt()` / `rebuild_tts()` 呼び出し時にも `_build_*_executors()` を再実行するため、実行時にバイナリがインストール/アンインストールされた場合でも正しく反映される。

**結論**: C++ エンジンが利用不可の環境でもアプリケーション全体の起動・動作に影響なし。設計は適切。

---

## 2. スキャフォールド設計の指摘事項

### CPP-1: kokoro_cpp がサンプルレート不一致を検出できない [中]

| 項目 | 内容 |
|------|------|
| ファイル | `kokoro_cpp.py:147`, `kokoro_cpp.py:184` |
| 深刻度 | 中 — 音声再生速度の歪み |

**問題**: `_synthesize_via_subprocess` は `sf.read()` の戻り値からサンプルレートを取得する (`audio_data, _sr = sf.read(...)`) が、`_sr` を捨てて `SAMPLE_RATE = 24000` をハードコードで使用している。

```python
# kokoro_cpp.py:184
audio_data, _sr = sf.read(tmp_file.name, dtype="float32")
return audio_data

# kokoro_cpp.py:147
yield Audio(audio_data, sample_rate=SAMPLE_RATE)  # SAMPLE_RATE = 24000
```

`tts-cli` が 24000Hz 以外のサンプルレートで WAV を出力した場合、`Audio` に誤ったサンプルレートが設定され、再生時に音声がピッチ/速度が変わる。MBC-12 検証レポートでも「Audio output sample rate consistency = unverified」と記載されている。

**推奨修正**:

```python
audio_data, actual_sr = sf.read(tmp_file.name, dtype="float32")
if actual_sr != SAMPLE_RATE:
    logger.warning(
        f"tts-cli output sample rate {actual_sr} differs from expected {SAMPLE_RATE}"
    )
return audio_data, actual_sr
```

呼び出し側で `Audio(audio_data, sample_rate=actual_sr)` を使用する。

---

### CPP-2: kokoro_cpp の `--use-metal` が非 macOS 環境で不適切 [中]

| 項目 | 内容 |
|------|------|
| ファイル | `kokoro_cpp.py:176-177`, `config.py:73-76` |
| 深刻度 | 中 — 起動失敗の可能性 |

**問題**: `KokoroCppConfig.gpu_backend` のデフォルト値は `"auto"` であり、`_synthesize_via_subprocess` では `gpu_backend != "cpu"` の場合に `--use-metal` フラグを付与する。

```python
# kokoro_cpp.py:176-177
if use_gpu:
    cmd.append("--use-metal")
```

Linux 環境で `gpu_backend="auto"` (デフォルト) のままだと、Metal 非対応環境で `--use-metal` が渡され、`tts-cli` が失敗する可能性がある。

**推奨修正**: `gpu_backend="auto"` の解決ロジックを追加し、`platform.system() == "Darwin"` のときのみ Metal を有効にする。もしくは `auto` のデフォルト解決を config バリデーション時に行う。

---

### CPP-3: kokoro_cpp が `speed` パラメータを無視する [低]

| 項目 | 内容 |
|------|------|
| ファイル | `kokoro_cpp.py:133-151` |
| 深刻度 | 低 — MBC-12 で既知 |

**問題**: `SpeechRequest.speed` は `handle_speech_request` で使用されない。Python 版の `kokoro.py:209` は `speed=request.speed` を渡しているが、kokoro_cpp では subprocess に `--speed` フラグを渡していない。

MBC-12 検証レポートで「`--speed` は TTS.cpp で非サポート」と記録済み。ユーザーが `speed != 1.0` を指定した場合に無視される挙動は、エラーにすべきか黙って無視すべきかの設計判断が必要。

**推奨**: `speed != 1.0` の場合に warning ログを出力し、パラメータが無視されることをユーザーに通知する。

---

### CPP-4: kokoro_cpp の `voices_dir` が未使用 (デッドフィールド) [低]

| 項目 | 内容 |
|------|------|
| ファイル | `kokoro_cpp.py:55`, `kokoro_cpp.py:86-90`, `kokoro_cpp.py:154-185` |
| 深刻度 | 低 — デッドコード |

**問題**: `KokoroCppModelFileSet.voices_dir` は `get_model_files()` で設定されるが、`_synthesize_via_subprocess` では使用されない。`--voice` フラグにはボイス名のみが渡され、ボイスファイルのディレクトリパスは渡されていない。

GGUF モデルではボイスデータがモデルファイルに埋め込まれている可能性があるが、分離されている場合は subprocess に渡す必要がある。`tts-cli` のバイナリが入手不可のため検証できていない。

**推奨**: TTS.cpp の実際の挙動を確認するまで保留。ボイスファイルが必要な場合は `--voices-dir` 等のフラグ追加が必要。不要な場合はフィールドを削除する。

---

### CPP-5: whisper_cpp に `diarized_json` ガードがない (防御的コーディングの欠落) [低]

| 項目 | 内容 |
|------|------|
| ファイル | `whisper_cpp.py:135-157` |
| 深刻度 | 低 — HTTP エンドポイント経由では到達しない |

**問題**: Python 版の `whisper.py:152-155` は `diarized_json` リクエストに対して `NotImplementedError` を送出するが、`whisper_cpp.py` の `handle_non_streaming_transcription_request` にはこのガードがない。

HTTP エンドポイント (`stt.py:41`) は `ResponseFormat = Literal["text", "json", "verbose_json", "srt", "vtt"]` で制限しているため、HTTP 経由では `diarized_json` は到達しない。しかし Realtime API 等の内部パスから直接ハンドラが呼ばれた場合、`_segments_to_transcription_response` の `match` 文で未マッチとなり `None` が返る。

**推奨**: 防御的コーディングとして whisper.py と同様の `diarized_json` ガードを追加する。

---

### CPP-6: whisper_cpp が `temperature` / `hotwords` を渡さない [情報]

| 項目 | 内容 |
|------|------|
| ファイル | `whisper_cpp.py:142-146` |
| 深刻度 | 情報のみ |

**現状**: `TranscriptionRequest` には `temperature` と `hotwords` フィールドがあるが、`whisper_cpp.py` の `whisper.transcribe()` 呼び出しではこれらを渡していない。

```python
# whisper_cpp.py:142-146
segments = whisper.transcribe(
    request.audio.data,
    language=request.language,
    initial_prompt=request.prompt,
)
```

pywhispercpp の `PARAMS_SCHEMA` には `temperature` パラメータが存在するため、将来的に渡すことが可能。`hotwords` は pywhispercpp では対応していない。現時点ではデフォルト値が使用されるため機能的な問題はないが、Python 版 whisper.py との挙動差異になる。

---

## 3. 既知の残存リスク (MBC-12 未検証事項)

MBC-12 検証レポートで「未検証」とされた項目の残存リスクを評価する。

| 未検証項目 | リスク | 評価 |
|-----------|--------|------|
| kokoro_cpp subprocess 実際の動作 | 高 | tts-cli バイナリが Linux 環境で利用不可。CLI フラグの仮定が正しいか検証できていない |
| kokoro_cpp WAV 出力サンプルレート | 中 | CPP-1 で指摘済み。サンプルレート不一致時に音声歪みが発生する |
| kokoro_cpp voice ファイルハンドリング | 中 | CPP-4 で指摘済み。GGUF 内蔵 vs 外部ファイルの判断ができない |
| Docker kokoro-cpp 統合 | 低 | TTS.cpp が macOS PoC であるため、Linux Docker 統合は TTS.cpp の Linux 対応待ち |
| Docker whisper-cpp イメージビルド | 低 | `INSTALL_WHISPER_CPP=true` ビルド引数は追加済みだが、実際のイメージビルドは未検証 |

**リスク評価**: kokoro_cpp は TTS.cpp (mmwillet/TTS.cpp) の成熟度に強く依存している。現時点では macOS PoC の段階であり、本番投入には TTS.cpp 側の Linux 対応が前提条件となる。whisper_cpp は pywhispercpp v1.5.0 の API が検証済みであり、残存リスクは低い。

---

## 4. テストカバレッジ

### TC-1: whisper_cpp / kokoro_cpp のテストが存在しない [高]

| 項目 | 内容 |
|------|------|
| 深刻度 | 高 — テストゼロ |

`tests/` ディレクトリに whisper_cpp および kokoro_cpp に関するテストファイルが存在しない。grep による検索でもテストコード内にこれらのモジュールへの参照は見つからなかった。

#### 必要なテスト (推奨)

**単体テスト (モック可、バイナリ不要)**:

| テスト | 対象 | 目的 |
|--------|------|------|
| `_find_ggml_model_file` | `whisper_cpp.py:106-112` | .bin/.gguf の優先順位、ファイルなし時の FileNotFoundError |
| `_find_model_file` | `kokoro_cpp.py:99-105` | .gguf/.bin/.onnx の優先順位、ファイルなし時の FileNotFoundError |
| `_find_voices_dir` | `kokoro_cpp.py:108-112` | voices ディレクトリ検出、存在しない場合に None |
| `_segment_start_seconds` / `_segment_end_seconds` | `whisper_cpp.py:219-224` | centiseconds → seconds 変換 |
| `_segments_to_transcription_response` | `whisper_cpp.py:227-268` | 全 ResponseFormat (text/json/verbose_json/vtt/srt) |
| `_segments_to_translation_response` | `whisper_cpp.py:271-311` | 同上 |
| `is_whisper_cpp_available` | `whisper_cpp.py:52-58` | import 成功/失敗時の戻り値 |
| `is_kokoro_cpp_available` | `kokoro_cpp.py:49-50` | バイナリ存在/不在時の戻り値 |
| `WhisperCppConfig` | `config.py:67-70` | デフォルト値、gpu_backend バリデーション |
| `KokoroCppConfig` | `config.py:73-76` | デフォルト値、gpu_backend バリデーション |

**結合テスト (subprocess モック)**:

| テスト | 対象 | 目的 |
|--------|------|------|
| `_synthesize_via_subprocess` 正常系 | `kokoro_cpp.py:154-185` | subprocess 呼び出し引数の検証、WAV 読み込み |
| `_synthesize_via_subprocess` 異常系 | 同上 | 非ゼロ exit code 時の RuntimeError |
| `_synthesize_via_subprocess` タイムアウト | 同上 | 120s タイムアウトの動作 |
| `KokoroCppModelManager.handle_speech_request` | `kokoro_cpp.py:132-151` | Generator プロトコルの準拠、Audio 生成 |
| `WhisperCppModelManager.handle_*` | `whisper_cpp.py:134-212` | モック transcribe での各ハンドラ |

**グレースフルデグレード確認テスト**:

| テスト | 目的 |
|--------|------|
| `ExecutorRegistry` C++ 未インストール時 | executor リストから除外されること |
| `ExecutorRegistry` C++ インストール時 | executor リストに含まれること |
| `rebuild_tts` 後の C++ executor 状態 | 再構築後も is_available チェックが反映されること |

---

### TC-2: 既存テストの C++ 関連カバレッジ [情報]

既存テストスイートにおける間接的なカバレッジ:

| テストファイル | C++ 関連カバレッジ | 評価 |
|---------------|-------------------|------|
| `config_test.py` | WhisperCppConfig / KokoroCppConfig のテストなし | 不足 |
| `config_manager_test.py` | ConfigManager 経由で ExecutorRegistry が構築されるが、C++ executor の条件付き登録は検証されていない | 不足 |
| `config_api_test.py` | 設定変更 API テストに C++ 関連なし | 影響なし |
| `model_manager_test.py` | faster-whisper のみを使用、whisper_cpp は未対象 | 不足 |
| `speech_test.py` | ローカル TTS テストだが kokoro_cpp は未対象 | 不足 |

---

## 5. whisper_cpp と kokoro_cpp の設計比較

既存の Python エンジン (whisper.py, kokoro.py) との設計一貫性を確認する。

| 観点 | whisper.py | whisper_cpp.py | kokoro.py | kokoro_cpp.py |
|------|-----------|----------------|-----------|---------------|
| ModelRegistry | WhisperModelRegistry | WhisperCppModelRegistry | KokoroModelRegistry | KokoroCppModelRegistry |
| ModelFileSet | WhisperModelFiles | WhisperCppModelFileSet | KokoroModelFiles | KokoroCppModelFileSet |
| ModelManager | WhisperModelManager | WhisperCppModelManager | KokoroModelManager | KokoroCppModelManager |
| BaseModelManager 継承 | OK | OK | OK | OK |
| HfModelFilter | library_name=ctranslate2 | model_name=whisper.cpp | library_name=onnx, tags={speaches,kokoro} | library_name=gguf, model_name=Kokoro |
| handler protocol | TranscriptionHandler | 実装あり (手動) | SpeechHandler | 実装あり (手動) |
| tracing | @traced / @traced_generator | @traced / @traced_generator | @traced_generator | @traced_generator |
| tqdm_class 対応 | OK | OK | OK | OK |

**一貫性は概ね保たれている。** フィルタの重複もない (HfModelFilter の discriminator が異なる)。

### 偽ストリーミングについて (既知の制限事項)

`whisper_cpp.py:159-185` の `handle_streaming_transcription_request` は、`transcribe()` が `List[Segment]` を返すため、真のストリーミングではない (全セグメントが一括生成された後にイテレーションが開始される)。MBC-12 検証レポートで「`new_segment_callback` 統合が将来の改善」と記載済みであり、本レビューでは新規指摘としない。

---

## 総合評価

| 深刻度 | 件数 | 内容 |
|--------|------|------|
| 高 | 1 | TC-1 (C++ エンジンのテストがゼロ) |
| 中 | 2 | CPP-1 (サンプルレート不一致), CPP-2 (--use-metal 非 macOS) |
| 低 | 3 | CPP-3 (speed 無視), CPP-4 (voices_dir 未使用), CPP-5 (diarized_json ガード) |
| 情報 | 1 | CPP-6 (temperature/hotwords 未渡し) |
| OK | 1 | GD-1 (グレースフルデグレード) |

**テストの欠如が最大のリスク**。スキャフォールドの設計自体は既存 Python エンジンとの一貫性が保たれており、グレースフルデグレードも適切に実装されている。ただし kokoro_cpp は TTS.cpp の成熟度に依存しており、本番投入前に subprocess 実行パスの検証が必須。whisper_cpp は pywhispercpp の API 検証が完了しており、テスト追加が完了すれば本番利用可能な状態に近い。
