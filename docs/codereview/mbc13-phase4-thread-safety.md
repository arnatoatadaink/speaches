# MBC-13 Phase 4: スレッド安全性レビュー

**レビュー対象**: ConfigManager のロック戦略、ExecutorRegistry 部分再構築時の競合、lazy property の初期化競合、config router の read-modify-write race、in-flight ストリームの安全性  
**観点**: マルチスレッド環境下でのデータ整合性、競合状態、デッドロック  
**日付**: 2026-06-24  

---

## 前提: 並行性モデル

レビューの前提として、FastAPI/Starlette の並行性モデルを明確にする。

- **sync `def` エンドポイント** (`config.py`, `speech.py`, `stt.py`): Starlette のスレッドプール (デフォルト最大 40 スレッド) で実行される。OS レベルで真に並行する。
- **async `def` エンドポイント** (`chat.py`, `realtime_ws.py`): イベントループ上で実行される。I/O 待ち中に他のコルーチンが進行する。

したがって、config 更新 (`update_tts_backend`, `update_lang_backend`) は sync `def` であり、in-flight の TTS/STT リクエスト (同じく sync `def`) と **OS スレッドレベルで真に並行実行** される。chat/realtime はイベントループ上だが、スレッドプールからの状態変更がイベントループのスナップショットと交差する可能性がある。

---

## 指摘事項

### TS-1: config router の read-modify-write race (lost update) [高]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/routers/config.py:20-27`, `config.py:30-37` |
| 深刻度 | 高 — データ消失 |

**問題**: `update_tts_backend` と `update_lang_backend` の両方が、ロック外で `config_manager.overrides` を読み取り、対象外のフィールドを引き継いだ `ConfigOverrides` を構築してから `update_overrides()` (ロック内) に渡す。

```python
# config.py:20-27 (update_tts_backend)
def update_tts_backend(body: TtsBackendConfig, config_manager: ConfigManagerDependency):
    overrides = ConfigOverrides(
        tts_backend=body,
        lang_backend=config_manager.overrides.lang_backend,  # ロック外で読み取り
    )
    config_manager.update_overrides(overrides)  # ロック内で書き込み
```

**シナリオ**: 2つのリクエストが並行実行される場合:

1. Thread A: `update_tts_backend` — `config_manager.overrides.lang_backend` を読む (= 旧値 L1)
2. Thread B: `update_lang_backend` — `config_manager.overrides.tts_backend` を読む (= 旧値 T1)
3. Thread B: `update_overrides(ConfigOverrides(tts_backend=T1, lang_backend=L2))` — lang を更新、tts は T1 を保持
4. Thread A: `update_overrides(ConfigOverrides(tts_backend=T2, lang_backend=L1))` — tts を更新するが、**lang を L1 に巻き戻す (Thread B の L2 が消失)**

`update_overrides()` 内の `threading.Lock` は write の排他制御のみで、read-compute-write 全体をアトミックにしない。

**影響**: UI Settings タブから TTS と LANG を短時間に連続変更した場合、一方の設定変更が消失する。

**推奨修正**: read-merge-write の全体をロック内で実行するよう、`ConfigManager` にフィールド単位の更新メソッドを追加する。

```python
# ConfigManager に追加
def update_tts_backend(self, tts_backend: TtsBackendConfig) -> None:
    with self._lock:
        self._overrides = self._overrides.model_copy(update={"tts_backend": tts_backend})
        self._effective = self._overrides.merge_into(self._base_config)
        self._executor_registry.rebuild_tts(self._effective)
        self._completion_client = self._build_completion_client()
        old_forwarder = self._api_tts_forwarder
        self._api_tts_forwarder = self._build_api_tts_forwarder()
        if old_forwarder is not None:
            old_forwarder.close()
        self._save_overrides()
```

router 側はフィールド単位のメソッドを呼ぶだけになる:

```python
@router.put("/v1/config/tts-backend")
def update_tts_backend(body: TtsBackendConfig, config_manager: ConfigManagerDependency):
    config_manager.update_tts_backend(body)
    return config_manager.effective_config.model_dump(mode="json")
```

---

### TS-2: in-flight ストリームの安全性 — 3 リソースで 3 つの異なる挙動 [高]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/config_manager.py:80-90`, `src/speaches/executors/shared/registry.py:155-171` |
| 深刻度 | 高 — in-flight リクエストの中断 |

**問題**: `update_overrides()` 実行時に in-flight のリクエストが存在する場合、3 つのリソースで挙動が異なる。

| リソース | `update_overrides()` 時の挙動 | in-flight リクエストへの影響 |
|----------|-------------------------------|-------------------------------|
| ローカル TTS Executor | `rebuild_tts()` → `_graceful_shutdown()` で `ref_count==0` のモデルのみ unload | **安全**: in-flight は `SelfDisposingModel.__enter__` で ref_count を保持 |
| API TTS Forwarder | `old_forwarder.close()` で **即座に** httpx.Client を close | **危険**: in-flight の `_synthesize_via_api` が `StreamingResponse` で body をストリーム中に `httpx.Client` が閉じられ、クライアントに不完全なレスポンスが返る |
| Completion Client | 旧インスタンスを単純に置換、close なし | **安全 (リーク)**: 旧 `AsyncCompletions` は GC まで残り、in-flight の chat/realtime は完走する。ただし close されないため微小なリソースリーク |

**最も危険なのは API TTS Forwarder のハードクローズ**:

```python
# config_manager.py:86-89
old_forwarder = self._api_tts_forwarder
self._api_tts_forwarder = self._build_api_tts_forwarder()
if old_forwarder is not None:
    old_forwarder.close()  # in-flight の StreamingResponse が中断される
```

`speech.py:86` の `_synthesize_via_api` は `get_api_tts_forwarder()` で forwarder を取得し、`iter_response_bytes(response)` でストリーミング中に forwarder の underlying `httpx.Client` が close されると、`response.iter_bytes()` が例外を送出する。

**推奨修正**:
1. API TTS Forwarder: ref-count 方式を導入するか、close を遅延させる (古いレスポンスが完了するまで close しない)
2. Completion Client: 旧インスタンスの明示的 close を追加する (現状はリークだが安全)

---

### TS-3: ロック戦略 — writes locked, reads unlocked (cross-attribute inconsistency) [中]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/config_manager.py:52-78` |
| 深刻度 | 中 — 一時的な不整合、データ破壊なし |

**問題**: `ConfigManager` の全プロパティ (`effective_config`, `executor_registry`, `completion_client`, `api_tts_forwarder`) はロックなしで読み取られる。書き込み (`update_overrides`) のみがロックを取得する。

CPython の GIL により、参照の読み取り自体はアトミック (中途半端なポインタを読むことはない) なので、メモリ破壊は発生しない。しかし、**複数の属性を跨いで読む場合に一貫性が保証されない**。

```python
# speech.py:152-154 (synthesize)
if config.tts_backend.backend == "api":  # (1) config を読む → "local"
    return _synthesize_via_api(body)     # (2) ここで update_overrides が実行されて backend="api" に変わる
return _synthesize_locally(...)          # (3) "local" パスに入るが、executor_registry は新しい状態
```

**影響**: 設定変更の過渡期 (ミリ秒オーダー) に、config と executor_registry の状態が不一致になる可能性がある。実運用では設定変更は低頻度のため、影響は限定的。

**推奨**: 現時点では許容可能。将来的にアトミックスナップショット (全属性を一括で読む) を検討する場合は、`ConfigManager.snapshot()` のようなメソッドでロック下にスナップショットを作成する方式が考えられる。

---

### TS-4: lazy property の初期化競合 [低]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/config_manager.py:69-78` |
| 深刻度 | 低 — 初回アクセス時のみ |

**問題**: `completion_client` と `api_tts_forwarder` の lazy initialization はロックなしで実行される。

```python
@property
def completion_client(self) -> AsyncCompletions:
    if self._completion_client is None:        # Thread A: None を確認
        # Thread B: None を確認 (A がまだ代入していない)
        self._completion_client = self._build_completion_client()  # 両方がビルド
    return self._completion_client
```

**影響**: 複数スレッドが初回同時アクセスした場合、2 つのインスタンスが生成され、一方は orphaned (close されない) になる。初回アクセスは通常アプリ起動直後の最初のリクエスト時のみであり、`update_overrides()` 以降はロック内でセットされるため、実運用での影響は極めて限定的。

**推奨**: `__init__` で eager に初期化するか、lazy init を `self._lock` で保護する。優先度は低い。

---

### TS-5: ExecutorRegistry 部分再構築時の競合 [低]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/executors/shared/registry.py:150-158`, `base_model_manager.py:61-133` |
| 深刻度 | 低 — 実害なし (設計上の注意点) |

**現状分析**:

1. **ref_count による保護は正しく機能する**: `SelfDisposingModel.__enter__` で `ref_count` を increment し、`__exit__` で decrement する。`_graceful_shutdown` は `ref_count==0` のモデルのみ unload する。in-flight リクエストが ref を保持している間はモデルは unload されない。

2. **ジェネレータベースのハンドラの微妙なギャップ**: `handle_speech_request` (kokoro.py:223) は `with self.load_model(request.model) as tts:` でジェネレータ内で ref を保持するが、ジェネレータの body は最初の `next()` まで実行されない。`find_executor_for_model_or_raise` で executor を取得してからジェネレータの iteration 開始までの間に `rebuild_tts` が実行されると、古い executor のモデルが一旦 unload された後に再ロードされる可能性がある。ただし、ジェネレータの `with` ブロック内で `load_model` を呼ぶため、モデルは正しく再ロードされ、データ破壊は発生しない (パフォーマンスのみの影響)。

3. **デッドロックの可能性**: ロック取得順序は一貫している。`_graceful_shutdown` は `sdm.rlock` を取得し (`base_model_manager.py:166`)、`_decrement_ref` は `sdm.rlock` のみを取得する。`unload_model` は `manager._lock` を解放した後に `sdm.unload()` (= `sdm.rlock`) を呼ぶ (`base_model_manager.py:157-158`)。ロック順序の逆転は確認されず、**デッドロックのリスクはない**。

4. **`rebuild_stt()` は現在呼び出されていない**: `update_overrides()` は `rebuild_tts()` のみを呼び、`rebuild_stt()` はメソッドとして存在するが未使用。STT 設定変更 API が存在しないため、現時点では問題なし。

---

### TS-6: get_config_manager() のシングルトン初期化競合 [低]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/config_manager.py:135-139` |
| 深刻度 | 低 — 起動時のみ |

**問題**: `get_config_manager()` のグローバルシングルトン初期化はロックなしで実行される。

```python
def get_config_manager() -> ConfigManager:
    global _config_manager
    if _config_manager is None:
        _config_manager = ConfigManager(Config())  # 複数スレッドが同時に実行可能
    return _config_manager
```

`create_app()` (`main.py:117`) が初回呼び出しを行うため、FastAPI のリクエスト処理開始前にシングルトンが確立される。実運用では問題にならないが、テスト環境でマルチスレッドから同時にアクセスした場合に複数インスタンスが生成される可能性がある。

**推奨**: `init_config_manager()` (Phase 3 IG-1 で指摘済みの未使用関数) を `create_app()` で明示的に呼び出す方式に統一し、lazy init を削除する。

---

### TS-7: DownloadTracker の version チェックなし SSE ポーリング [情報]

| 項目 | 内容 |
|------|------|
| ファイル | `src/speaches/download_tracker.py:126-213` |
| 深刻度 | 情報のみ |

**現状**: `DownloadTracker` のロック戦略は適切に実装されている。全ての read/write が `self._lock` で保護されており、`_version` カウンタも正しく increment されている。`version` プロパティはロックなしで読まれるが (`download_tracker.py:134`)、int の read は GIL 下でアトミックであり、SSE ポーリングの判定に使われるだけなので、一貫性の要件は低い。

**ポジティブ所見**: スレッド安全性の観点から、`DownloadTracker` は MBC 実装の中で最も堅牢な設計となっている。

---

## 総合評価

| 深刻度 | 件数 | 内容 |
|--------|------|------|
| 高 | 2 | TS-1 (config RMW race), TS-2 (in-flight forwarder close) |
| 中 | 1 | TS-3 (cross-attribute inconsistency) |
| 低 | 3 | TS-4 (lazy init race), TS-5 (rebuild contention), TS-6 (singleton init) |
| 情報 | 1 | TS-7 (DownloadTracker — ポジティブ所見) |

**TS-1 は実際にデータ消失を引き起こすバグ** であり、修正が必要。推奨修正案を提示済み。

**TS-2 は in-flight の API TTS ストリーミングを中断するバグ** であり、TS-1 の修正と合わせて対応すべき。

他の指摘事項は設計上の注意点であり、現時点では実運用に重大な影響を与える可能性は低い。
