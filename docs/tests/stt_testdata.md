# STT テストデータ — talk_room 向け

Qwen-ASR 導入にあたり、talk_room の利用シナリオに即した STT 精度を検証するためのテストデータ。
Whisper 系モデルとの比較に使用する。

## テスト方法

1. TTS で各テスト文から音声を生成（`POST /v1/audio/speech`）
2. 生成した音声を STT に入力（`POST /v1/audio/transcriptions`）
3. 期待テキストと照合し、WER / CER を算出

```bash
SPEACHES=http://localhost:8004
TTS_MODEL="speaches-ai/Kokoro-82M-v1.0-ONNX"
STT_MODEL="<target-model>"

# Step 1: TTS で音声生成
curl -s "$SPEACHES/v1/audio/speech" \
  -H "Content-Type: application/json" \
  --output test.wav \
  -d '{"input":"<text>","model":"'$TTS_MODEL'","voice":"<voice>","response_format":"wav"}'

# Step 2: STT で文字起こし
curl -s "$SPEACHES/v1/audio/transcriptions" \
  -F "file=@test.wav" -F "model=$STT_MODEL" -F "language=<lang>"
```

## 評価基準

| 指標 | 合格ライン | 備考 |
|------|-----------|------|
| 英語 WER | ≤ 10% | 会話練習で許容できるレベル |
| 日本語 CER | ≤ 15% | カタカナ語・固有名詞の揺れを許容 |
| レイテンシ | ≤ 5秒 (5秒音声あたり) | リアルタイム会話に必要 |

---

## EN: カフェ注文シナリオ

TTS voice: `af_heart` / `am_adam`

### EN-CAFE-01: 基本注文

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| EN-CAFE-01a | Hi, can I get an iced americano, please? | beginner | 基本注文文 |
| EN-CAFE-01b | I'd like a caffè latte and a blueberry muffin. | beginner | 複数品目 + 外来語 (caffè) |
| EN-CAFE-01c | Could I have a large matcha latte with oat milk? | intermediate | カスタマイズ指定 |

### EN-CAFE-02: 数量・金額

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| EN-CAFE-02a | Two house coffees and one croissant, please. | beginner | 数量表現 |
| EN-CAFE-02b | That'll be twelve seventy-five, right? | intermediate | 金額の聞き取り |
| EN-CAFE-02c | Can I pay with a twenty? Do you have change for that? | intermediate | 支払い会話 |

### EN-CAFE-03: やりとり・確認

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| EN-CAFE-03a | Sorry, I actually meant decaf. Could you change that? | intermediate | 訂正・言い直し |
| EN-CAFE-03b | Um, let me think... I'll go with the house coffee. | beginner | フィラー (um) + 口語表現 |
| EN-CAFE-03c | Is the blueberry muffin gluten-free, by any chance? | advanced | 丁寧な質問 + 専門語 |

---

## EN: 面接シナリオ

TTS voice: `am_eric` / `af_nova`

### EN-INT-01: 自己紹介

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| EN-INT-01a | My name is Tanaka, and I'm a software engineer with five years of experience. | intermediate | 人名 + 職歴表現 |
| EN-INT-01b | I graduated from the University of Tokyo in twenty eighteen. | intermediate | 大学名 + 年号 |
| EN-INT-01c | I've been working on machine learning projects, mainly natural language processing. | advanced | 技術用語 |

### EN-INT-02: 質疑応答

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| EN-INT-02a | Could you tell me more about the team structure? | intermediate | 丁寧な質問 |
| EN-INT-02b | One of my strengths is that I can communicate complex technical ideas clearly. | advanced | 長い複文 |
| EN-INT-02c | I'm looking for a role where I can grow as a leader while still writing code. | advanced | 抽象的な表現 |

---

## EN: 日常会話シナリオ

TTS voice: `af_sarah` / `am_liam`

### EN-DAILY-01: 短発話・あいづち

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| EN-DAILY-01a | Yeah, that sounds great. | beginner | 短い応答 |
| EN-DAILY-01b | Really? I didn't know that. | beginner | 短い感嘆 |
| EN-DAILY-01c | Uh-huh, go on. | beginner | フィラー + 相槌 |

### EN-DAILY-02: 道案内・場所

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| EN-DAILY-02a | Excuse me, how do I get to Shinjuku station from here? | intermediate | 固有名詞 (日本の地名) |
| EN-DAILY-02b | Take the second left, and it's right next to the convenience store. | intermediate | 方向指示 |

---

## JA: カフェ注文シナリオ

TTS voice: `jf_alpha` / `jm_kumo`

### JA-CAFE-01: 基本注文

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| JA-CAFE-01a | すみません、アイスコーヒーをひとつお願いします。 | beginner | 基本注文 |
| JA-CAFE-01b | カフェラテのホットとクロワッサンをください。 | beginner | カタカナ語複数 |
| JA-CAFE-01c | 抹茶ラテを豆乳に変更できますか？ | intermediate | カスタマイズ |

### JA-CAFE-02: 数量・金額

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| JA-CAFE-02a | コーヒー二つとマフィンひとつで合計いくらですか？ | beginner | 数量 + 質問 |
| JA-CAFE-02b | 千二百七十五円ですね。カードで払えますか？ | intermediate | 金額 + 支払い |

### JA-CAFE-03: やりとり

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| JA-CAFE-03a | あ、やっぱりデカフェに変えてもらえますか？ | intermediate | 訂正の口語表現 |
| JA-CAFE-03b | えっと、ちょっと迷ってるんですけど、おすすめありますか？ | intermediate | フィラー + 口語 |
| JA-CAFE-03c | このマフィンはアレルギー表示ってありますか？ | advanced | 専門的な質問 |

---

## JA: 面接シナリオ

TTS voice: `jf_alpha` / `jm_kumo`

### JA-INT-01: 自己紹介

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| JA-INT-01a | 田中太郎と申します。ソフトウェアエンジニアとして五年間働いてきました。 | intermediate | 人名 + 職歴 |
| JA-INT-01b | 東京大学工学部を二千十八年に卒業しました。 | intermediate | 大学名 + 年号 |
| JA-INT-01c | 前職では自然言語処理を中心に機械学習のプロジェクトに携わっていました。 | advanced | 技術用語の連続 |

### JA-INT-02: 質疑応答

| ID | テキスト | 難易度 | 観点 |
|----|---------|--------|------|
| JA-INT-02a | チームの体制について詳しく教えていただけますか？ | intermediate | 敬語 |
| JA-INT-02b | 技術的に複雑な内容をわかりやすく伝えることが得意です。 | advanced | 長い丁寧文 |

---

## エッジケース

TTS voice: 各言語の標準ボイス

### EDGE-01: 極端なケース

| ID | テキスト | 言語 | 観点 |
|----|---------|------|------|
| EDGE-01a | Yes. | en | 最短発話 (1単語) |
| EDGE-01b | はい。 | ja | 最短発話 (1単語) |
| EDGE-01c | I'd like a grande caffè latte with an extra shot of espresso, two pumps of vanilla syrup, oat milk instead of whole milk, and could you make that extra hot, please? | en | 長い1文 |
| EDGE-01d | アイスのカフェモカのトールサイズをソイミルクに変更して、ホイップクリーム多めでチョコレートソース追加でお願いします。 | ja | 長い1文 (カタカナ多) |

### EDGE-02: コードスイッチ・混合

| ID | テキスト | 言語 | 観点 |
|----|---------|------|------|
| EDGE-02a | WiFiのパスワードを教えてもらえますか？ | ja | 英略語混在 |
| EDGE-02b | すみません、check pleaseでお願いします。 | ja→en | 言語切り替え |
| EDGE-02c | The meeting is at Roppongi Hills, third floor. | en | 日本語固有名詞 in 英語文 |

### EDGE-03: 数字・記号的表現

| ID | テキスト | 言語 | 観点 |
|----|---------|------|------|
| EDGE-03a | My phone number is zero nine zero, one two three four, five six seven eight. | en | 電話番号 |
| EDGE-03b | 予約は六月二十五日の午後三時からでお願いします。 | ja | 日付・時刻 |
| EDGE-03c | It's fifteen degrees outside, so you might want a jacket. | en | 気温の数値 |

---

## Whisper ベースライン（前回検証結果）

前回テスト (`docs/reports/speaches-stt-tts-llm-test-20250625.md`) で判明した既知の問題:

| モデル | 言語 | 問題 |
|--------|------|------|
| faster-whisper-medium | ja | 「トークルーム」→「トークウウム」、後半文欠落 |
| faster-whisper-large-v3 | ja | ハルシネーション（無関係なテキスト生成） |
| faster-whisper-medium | ja (男声) | 認識精度が極めて低い |
| faster-whisper-tiny | en | 精度良好（完全一致） |
| faster-whisper-small | en | 精度良好（完全一致） |

Qwen-ASR はこれらの既知問題が改善されているかを重点的に確認する。
