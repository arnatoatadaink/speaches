# MAIN-2 コードレビューレポート: preload_model 実装と周辺コード

**日付**: 2026-06-25
**対象コミット**: `7051bd5` (fix: MAIN-2 preload models into memory at startup, not just download)
**レビュー範囲**: MAIN-2 実装 + ExecutorRegistry/BaseModelManager/ModelRegistry 既存実装

---

## 1. 変更概要

MAIN-2 は起動時のモデルプリロードを「ダウンロードのみ」から「ダウンロード + メモリロード」に変更する修正。

### 変更ファイル

| ファイル | 変更内容 |
|---------|---------|
| `config.py` | `preload_models: list[str]` → `stt_model_preload` / `tts_model_preload` (各 `str \| None`) |
| `base_model_manager.py` | `SelfDisposingModel.preload()`, `BaseModelManager.preload_model()` 追加 |
| `registry.py` | `ExecutorRegistry.preload_model_by_id()` 追加 |
| `main.py` | `lifespan()` で `preload_model_by_id()` を呼び出すよう変更 |

---

## 2. 検出された問題

### P1 (Critical): preload_model_by_id がネットワーク API で全リモートモデルを列挙している

**箇所**: `src/speaches/executors/shared/registry.py:212-218`

```python
def preload_model_by_id(self, model_id: str, *, tqdm_class: type[Any] | None = None) -> None:
    for executor in self.all_executors():
        if model_id in [model.id for model in executor.model_registry.list_remote_models()]:
            # ...
```

`list_remote_models()` は `huggingface_hub.list_models()` を呼び出し、**HuggingFace Hub へのネットワークリクエスト**でモデル一覧を取得する。`all_executors()` は最大9個の executor を返すため、1モデルの preload で最大9回のネットワーク API 呼び出しが発生する。

**影響**:
- 既にストレージに存在するモデルでも、ローカルの存在チェックを行わずネットワーク列挙が走る
- ネットワーク遅延/タイムアウトで起動が長時間ブロックされる (ユーザー報告のタイムアウトの原因)
- オフライン環境で起動不可

**修正方針**:
1. `list_local_models()` / `get_model_repo_path()` でローカル存在を先にチェック
2. ローカルに存在しない場合のみ `list_remote_models()` + ダウンロードを実行
3. ローカルに存在する場合は直接 `preload_model()` に進む

### P1-sub: download_model_by_id にも同一の問題が既存

**箇所**: `src/speaches/executors/shared/registry.py:206-210`

```python
def download_model_by_id(self, model_id: str, *, tqdm_class: type[Any] | None = None) -> bool:
    for executor in self.all_executors():
        if model_id in [model.id for model in executor.model_registry.list_remote_models()]:
```

MAIN-2 以前から存在する同一パターン。preload_model_by_id はこの実装を踏襲しているが、根本的に `list_remote_models()` をモデルID検索に使うべきではない。

### P2 (Medium): preload_model_by_id が STT/TTS の種別を区別せず全 executor を走査

**箇所**: `src/speaches/executors/shared/registry.py:213`

```python
for executor in self.all_executors():
```

`stt_model_preload` で指定した STT モデル ID を全9個の executor (STT + TTS + VAD + speaker embedding + diarization) に対して検索している。`lifespan()` で `kind="STT"` / `kind="TTS"` を渡しているが、`preload_model_by_id()` はこの情報を受け取らず無駄な走査を行う。

**修正方針**: `preload_model_by_id()` に STT/TTS 種別パラメータを追加し、対応する executor 一覧のみを走査する。

### P3 (Low): list_remote_models の結果をリストに具現化してからリニアサーチ

**箇所**: `src/speaches/executors/shared/registry.py:214`

```python
if model_id in [model.id for model in executor.model_registry.list_remote_models()]:
```

`list_remote_models()` は Generator を返すが、リスト内包表記で全モデルを具現化してから `in` 検索している。`model_id` が見つかった時点で早期終了する `any()` + Generator を使うべき。ただし P1 が修正されればこのパスは稀にしか通らないため影響は軽微。

### P4 (Info): preload + TTL=0 の挙動が文書と一致するか曖昧

**箇所**: `base_model_manager.py:93-97`, `base_model_manager.py:119-126`

`preload()` は `ref_count` を操作せずにモデルをロードする。設計意図通り、TTL=0 でも preload 直後に unload されない。ただし、最初のリクエスト完了後 (`__exit__` → `_decrement_ref` → `ref_count=0` → `ttl==0`) で即 unload される。preload の効果は最初の1リクエストのみ。これは設計ドキュメントの「最初のリクエスト完了後は通常の TTL ベースのライフサイクル管理に従う」と整合するが、TTL=0 ユーザーにとって preload の価値が限定的であることは明記されていない。

---

## 3. 実装品質の評価

### 良い点

- `SelfDisposingModel.preload()` の rlock 取得と冪等性チェック (`if self.model is not None: return`) は正しい
- `preload()` が `_increment_ref` を呼ばないことで、ref_count ベースのライフサイクルを汚染しない設計
- `lifespan()` の例外処理 (`logger.exception`) が適切で、1モデルの失敗が他のプリロードをブロックしない
- config パラメータの STT/TTS 分離は妥当 (旧 `preload_models: list[str]` は種別不明で executor 特定困難だった)

### 改善推奨

- `download_model_files_if_not_exist` (model_registry.py:22-28) の例外キャッチが `Exception` で広すぎる。`FileNotFoundError` / `StopIteration` (get_model_files の next() 失敗) に限定すべき
- `preload_model()` (base_model_manager.py:178-181) は `load_model()` を呼んでから `preload()` を呼ぶが、`load_model()` は `SelfDisposingModel` を作成するのみでモデルはロードしない。命名が紛らわしい (`load_model` → `get_or_create_model_handle` 等が明確)

---

## 4. 既存コードの問題 (MAIN-2 以前から存在)

### E1: ModelRegistry.download_model_files_if_not_exist の例外ベース制御フロー

**箇所**: `src/speaches/model_registry.py:22-28`

```python
def download_model_files_if_not_exist(self, model_id: str, *, tqdm_class: type[Any] | None = None) -> bool:
    try:
        self.get_model_files(model_id)
    except Exception:
        self.download_model_files(model_id, tqdm_class=tqdm_class)
        return True
    return False
```

`get_model_files()` の例外でローカル存在を判定しているが、`Exception` を catch しているため、ネットワークエラーやパーミッションエラーでも再ダウンロードが走る可能性がある。

### E2: list_model_files の None 返却がジェネレータ型注釈と不整合

**箇所**: `src/speaches/hf_utils.py:177-186`

```python
def list_model_files(...) -> Generator[Path]:
    repo_path = get_model_repo_path(model_id, cache_dir=cache_dir)
    if repo_path is None:
        return None  # Generator[Path] なのに None を返す
```

型注釈は `Generator[Path]` だが `return None` している。呼び出し元 (`get_model_files`) は `list()` で受けるため実行時エラーにはならないが、型安全性が損なわれている。

---

## 5. TODO 登録推奨

| TODO ID | タイトル | 優先度 | 概要 |
|---------|---------|--------|------|
| MAIN-6 | fix: preload/download がネットワークAPIでモデル検索する問題 | P1 | `preload_model_by_id` / `download_model_by_id` が `list_remote_models()` (ネットワーク) でモデルID検索。ローカル存在チェック (`list_local_models` / `get_model_repo_path`) を優先する方式に変更 |
| MAIN-7 | refactor: preload_model_by_id の executor 走査を STT/TTS 種別で限定 | P3 | 全9 executor を走査せず、STT/TTS 種別パラメータで対応 executor のみ走査 |
