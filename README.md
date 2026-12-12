# switchbot-controller

SwitchBot カーテンを **日本語・英語の自然文** で操作する CLI です。
Control SwitchBot curtains with natural Japanese or English sentences.

```
> カーテンを閉めて
✅ リビング: 閉めます
> open halfway
✅ リビング: Setting to 50% open
> 3割閉めて
✅ リビング: 70% 開いた状態にします
> how open is it?
  リビング: 70% open  battery 92%
```

## 必要なもの / Requirements

- Python 3.10 以上
- SwitchBot カーテン（Curtain / Curtain 3）
- 次のどちらか
  - **Bluetooth 付きの PC**（トークン不要・設定不要。おすすめ）
  - **SwitchBot ハブ** + トークン（離れた場所やネット経由で操作したい場合）
- 音声操作する場合はマイク

```powershell
python -m pip install -r requirements.txt
```

## いちばん簡単な使い方: Bluetooth で直接（トークン不要）

PC に Bluetooth があれば、設定なしで近くのカーテンを見つけて操作できます。

```powershell
python -m switchbot_controller
```

- `.env` にトークンが無ければ自動でこの方式になります（`--ble` で強制も可）
- PC 側のペアリングや SwitchBot アプリの設定は不要です。ただし電波の届く範囲（同じ部屋〜隣の部屋くらい）でしか使えません
- 名前は `Curtain-EE01` のように MAC アドレスの末尾になります。`.env` に
  `SWITCHBOT_NAMES=AA:BB:CC:DD:EE:01=右,AA:BB:CC:DD:EE:02=左` と書くと「右のカーテンを閉めて」のように呼べます
- 一覧に出る MAC アドレスは「一覧 / list」で確認できます

## セットアップ（クラウド API を使う場合）/ Setup (cloud)

1. SwitchBot アプリ → プロフィール → 設定 → **アプリバージョンを10回タップ** →
   「開発者向けオプション」で **トークン** と **クライアントシークレット** を取得
2. `.env.example` を `.env` にコピーして値を入れる

   ```
   SWITCHBOT_TOKEN=xxxxxxxx
   SWITCHBOT_SECRET=xxxxxxxx
   ```

   `.env` は `.gitignore` に入っているので GitHub には上がりません。

## 音声で操作 / Voice control

```powershell
python -m switchbot_controller --voice    # おすすめ: Enter を押してから話す（文字入力も可）
python -m switchbot_controller --listen   # ハンズフリー：話しかけるだけ
```

- `--voice` は Enter を押したときだけ聞き、話し終わって黙ると自動で認識します（push-to-talk 方式）。テレビや会話に反応しないのでおすすめです

- 「カーテンを半分閉めて」「Open the curtains halfway」のように、日本語でも英語でも話せます（自動で判定）
- 音声認識は [faster-whisper](https://github.com/SYSTRAN/faster-whisper) を **PC 上で** 動かします。音声はネットに送られません
- 初回だけ認識モデルをダウンロードします（base: 約 150MB）。`--model small` にすると精度が上がる代わりに遅くなります
- `--listen` ではカーテン操作と解釈できない会話やテレビの音は無視します。ただしテレビが「閉めて」と言えば反応するので注意
- Windows のスマート アプリ コントロール等で PyAV (`av`) の DLL がブロックされる環境でも、マイク入力では av を使わないので動きます

## 使い方 / Usage

```powershell
python -m switchbot_controller                 # 対話モード / interactive
python -m switchbot_controller 半分開けて       # 1回だけ / one-shot
python -m switchbot_controller open 30%
python -m switchbot_controller --dry-run       # API を呼ばずに解釈だけ確認 / parse only
python -m switchbot_controller --voice         # 音声 / voice
```

| 入力例 | English | 結果（開き具合） |
|---|---|---|
| カーテンを閉めて / 全閉 | close the curtain / shut | 0% |
| カーテンを開けて / 全開 | open the curtains / open fully | 100% |
| 半分開けて / 半分にして | open halfway / half | 50% |
| 30%開けて / 三割開けて | open 30% / open thirty percent | 30% |
| 30%閉めて / 3割閉めて | close 30% | 70% |
| 少し開けて | open a little | 20% |
| 少し閉めて | close a bit | 80% |
| 止めて / ストップ | stop / wait | 停止 |
| 今どれくらい開いてる？ | how open is it? / status | 状態表示 |
| 一覧 | list | カーテン一覧 |
| 終了 | exit / quit | 終了 |

- 「X% 開けて」は X% 開いた状態、「X% 閉めて」は X% 閉じた状態として解釈します。
- 入力にアプリでの **デバイス名** を含めるとそのカーテンだけ動きます（例:「寝室のカーテンを閉めて」）。含めなければ全カーテンが動きます。
- 返事は入力と同じ言語で返します。

## 仕組み / How it works

- `switchbot_controller/parser.py` … ルールベースの自然文解析（日本語・英語、全角数字・漢数字・英語の数詞に対応）
- `switchbot_controller/voice.py` … マイク録音（簡易 VAD）と faster-whisper による音声認識
- `switchbot_controller/backends.py` … Bluetooth 直接操作 / クラウド API の切り替え
- `switchbot_controller/api.py` … [SwitchBot Open API v1.1](https://github.com/OpenWonderLabs/SwitchBotAPI) クライアント（HMAC 署名）
- `switchbot_controller/main.py` … 対話 CLI

## テスト / Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest
```
