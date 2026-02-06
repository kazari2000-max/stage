# AIコメンテーターシステム マニュアル

3人のAI（コメンテーターA, B, C）と司会者（ユーザー）による、リアルタイム会話および台本駆動型の番組進行システムです。
OpenAI Realtime API を使用し、低遅延での音声対話を実現しています。また、ESP32接続のVGAモニタ上のアバターとリップシンク連動します。

---

## 📂 ファイル構成

| ファイル名 | 役割 |
|---|---|
| **`main.py`** | メインプログラム。WebSocket接続、音声入出力、統合制御を行います。 |
| `avatar_controller.py` | アバター制御モジュール。ESP32へ描画コマンドをシリアル送信します。 |
| `script_loader.py` | 台本ファイル（YAML）を読み込むためのモジュールです。 |
| `demo_full.yaml` | 動作確認用のサンプル台本ファイルです。 |
| `config.py` | AIの設定（名前、声、性格、色）およびハードウェア設定（COMポート）を管理する設定ファイルです。 |
| `test_esp32.py` | ESP32とのシリアル通信テスト用スクリプトです。 |
| `.env` | APIキーなどの環境変数を設定するファイルです。 |

---

## 🛠️ 実行環境

### 必須要件
- **OS**: Windows (COMポート制御のため)
- **Python**: 3.10 以上 (推奨: 3.13)
- **OpenAI API Key**: `gpt-4o-realtime-preview` が使用可能なキー

### 依存ライブラリ
以下のパッケージを使用しています。
- `websockets`
- `pyaudio`
- `numpy`
- `pyserial`
- `python-dotenv`
- `PyYAML`

### インストール (uv 使用時)

#### Windows
```powershell
uv venv
uv pip install -r requirements.txt
.\venv\Scripts\activate
```

#### Mac (Homebrew installation required)
事前に [Homebrew](https://brew.sh/) を使って `portaudio` をインストールする必要があります（`pyaudio` のため）。
```bash
brew install portaudio
uv venv
uv pip install -r requirements.txt
source venv/bin/activate
```

#### Linux (Ubuntu/Debian)
事前に `portaudio19-dev` をインストールする必要があります。
```bash
sudo apt-get update
sudo apt-get install portaudio19-dev
uv venv
uv pip install -r requirements.txt
source venv/bin/activate
```

---

## ⚙️ セットアップ

### 1. 環境変数の設定
`.env` ファイルを作成し、OpenAI APIキーを設定してください。

```ini
OPENAI_API_KEY=sk-proj-xxxxxxxx...
```

### 2. 設定 (config.py または .env)

#### シリアルポートの設定
Windows以外（Mac/Linux）や、COMポート番号を変更したい場合は、`.env` ファイルに以下の設定を追記することで、プログラム書き換えなしでポートを指定できます。

**.env 設定例 (Mac/Linux)**
```ini
OPENAI_API_KEY=sk-proj-xxxxxxxx...

# シリアルポート設定 (Mac/Linuxではデバイスパスを指定)
PORT_A=/dev/tty.usbserial-0001
PORT_B=/dev/tty.usbserial-0002
PORT_C=/dev/tty.usbserial-0003
```

**.env 設定例 (Windows)**
```ini
# WindowsでもCOMポートを上書き可能
PORT_A=COM3
PORT_B=COM4
PORT_C=COM5
```

デフォルト設定（`config.py` 内）は以下のようになっています。
```python
# config.py
AGENTS = {
    "a": {
        "name": "コメンテーターA",
        # ...
        "port": os.getenv("PORT_A", "COM6"), # 環境変数 PORT_A を優先、なければ COM6
    }
}
```

---

## 🚀 実行方法

### 基本起動
```powershell
python main.py
```
起動するとマイク入力待機状態になり、コマンドプロンプト `cmd>` が表示されます。

### コマンド一覧
| コマンド | 説明 |
|---|---|
| **`script <file>`** | 台本を実行します (例: `script demo_full.yaml`) |
| **`debate <topic>`** | 指定したトピックでAI討論を開始します (例: `debate AIの未来`) |
| `1a`, `1b`, `1c` | 指定したAIと1対1のフリートークを開始します |
| `switch` | 1対1会話の相手を切り替えます (ローテーション) |
| `end` | 1対1会話を終了します |
| `history` | 直近の会話履歴を表示します |
| `clear` | 会話履歴を消去します |
| `stop` | 全ての会話・再生を停止します（緊急停止） |
| `help` | コマンド一覧を表示します |
| `exit` | プログラムを終了します |

---

## 📜 台本ファイル (YAML) の書き方

台本はYAML形式で記述します。主に以下の3つのセクションタイプがあります。

### 1. `pause` (進行待機)
ユーザー（MC）の操作を待ちます。画面にメッセージを表示し、Enterキーで次へ進みます。
```yaml
- id: 1
  type: pause
  message: "【MC】挨拶してください"
```

### 2. `sequence` (順次自動発話)
AIが指定された順序と内容でしゃべります。議論パートなどに使用します。
```yaml
- id: 2
  type: sequence
  steps:
    - agent: a
      text: "こんにちは、Aです。"
    - agent: b
      text: "Bです。話題を変えましょう。"
```

### 3. `1on1` (会話モード)
指定したAIとマイクを使って自由に会話できます。終了コマンドで次のセクションへ進みます。
```yaml
- id: 3
  type: 1on1
  agent: c
  intro_prompt: "MCの質問に答えて感想を述べてください"
```

### 4. `free_debate` (自律議論)
指定されたテーマについて、AI同士が互いの発言を踏まえて議論を自動進行します。
```yaml
- id: 4
  type: free_debate
  topic: "ホトトギスの鳴かせ方について"
  duration: 5        # ターン数
  order: [b, a, c]   # 発言順序
```

---

## ❓ トラブルシューティング

### ❌ `ModuleNotFoundError: No module named 'yaml'`
PyYAMLがインストールされていません。
`uv pip install PyYAML` (または `pip install PyYAML`) を実行してください。

### ❌ `OSError: [Errno -9988] Stream closed`
音声再生中に割り込みや停止を行った際に発生することがありますが、自動的に処理されるため動作に影響はありません。

### ❌ アバターが動かない
COMポートが正しいか確認してください。他のアプリがCOMポートを占有している可能性があります。
`python test_esp32.py` を実行して、単体テストを行ってください。
