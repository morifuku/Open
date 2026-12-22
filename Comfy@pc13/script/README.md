# 🟦 VisualStudio CodeでComfyUIを制御

詳細は[こちら](https://wiki.morifuku.net/%E5%8B%95%E7%94%BB%E7%94%9F%E6%88%90AI/02%20%F0%9F%9F%A6%20VisualStudio%20Code%E3%81%A7ComfyUI%E3%82%92%E5%88%B6%E5%BE%A1/index.html)

### 🟩 概要

Comfy UI DesctopのUIがクセが強くて馴染めない。また、手厚いClaude Codeのサポートを受けたい。ということで、VisualStudio Codeから以下を実現する方法を検討している。

* 入力ファイル、出力ファイル、設定ファイル、ワークフローファイル、その他各種ファイルをGitで管理する。
* Claude Codeに全面的にサポートしてもらい、─ ①各種便利スクリプトを作成、②Comfyやその他で発生した問題の解析と解決、③新機能のセットアップ、④その他 ─をやってもらう（ほぼ丸投げ）。
* VisualStudio CodeをComfyUIマシンだけで使用するのではなく、別の端末から、sshでComfy UIマシンにログインして操作できるようにする。

### 🟩 pythonスクリプトによるComfyUIの操作例

* Claude Codeにpythonのスクリプト群を書いてもらった。 こんなUIが欲しかった。これらを、VisualStudio Codeから実行できるようにする。

```
PS C:\Users\morif\Comfy@pc13\script> python comfy_status.py
ComfyUI  : http://127.0.0.1:8188  稼働中
Version  : ComfyUI 0.46.4 / PyTorch 2.12.1+cu130 / Python 3.13.12
RAM      : 空き 50.3 GB / 63.9 GB
GPU      : cuda:0 NVIDIA GeForce RTX 3060 : cudaMallocAsync
VRAM     : 使用 1.1 GB / 12.0 GB（torch 確保 0.0 GB）
Input    : C:\Users\morif\Comfy@pc13\INPUT
Output   : C:\Users\morif\Comfy@pc13\OUTPUT
Queue    : 実行中 0 / 待ち 0

PS C:\Users\morif\Comfy@pc13\script> python comfy_run.py workflows\zimage_turbo_t2i_api.json --set "Prompt.text=桜並木と富士山" --seed random 
ワークフロー: workflows\zimage_turbo_t2i_api.json（10 ノード）
  設定 5.text = "桜並木と富士山"
  seed 8.seed = 839306585527979
キュー登録: 36fe5505-bf53-4b9b-bbfe-0b9298e82fef（待ち 5 番）
  実行中 [3] VAE                                                         
  実行中 [7] Size                                                        
  実行中 [2] TextEncoder                                                 
  実行中 [5] Prompt                                                      
  実行中 [6] Negative                                                    
  実行中 [1] Model                                                       
  実行中 [4] Shift                                                       
  実行中 [8] Sampler                                                     
  実行中 [9] Decode                                                      
  実行中 [10] Save                                                       

完了（26.2 秒）
  出力: C:\Users\morif\Comfy@pc13\OUTPUT\script\zimage_00002_.png
PS C:\Users\morif\Comfy@pc13\script> 
```


### 🟩 ComfyUI Desktop を起動しなくても使える

`comfy_run.py` や `comfy_info.py` は、ComfyUI が動いていなければ自動でサーバーを起動する（Desktop の画面は開かない）。
起動方法（venv、モデルパス、INPUT/OUTPUT）は Desktop の設定 `%APPDATA%\Comfy Desktop\installations.json` から読むので、Desktop で Launch したときと同じ状態になる。初回はノードの読み込みに数十秒かかる。

```
python comfy_server.py start     # 手動で起動
python comfy_server.py status    # 稼働状況（このスクリプトで起動したものか、Desktop のものか）
python comfy_server.py log       # ログの末尾（script\.server\comfyui.log）
python comfy_server.py stop      # このスクリプトで起動したサーバーを止める（Desktop のものは止めない）
```

* `comfy_status.py` と `comfy_queue.py` は自動起動しない（状態確認やキュー操作のためだけには起動しない）。
* 自動起動をやめたいときは環境変数 `COMFY_AUTOSTART=0`。別のインスタンスを使うときは `COMFY_INSTANCE=名前`。
* スクリプトで起動したサーバーがポート 8188 を使っている間に Desktop で Launch すると、Desktop は別のポートで起動する。どちらか一方だけ使うこと。

### 🟩 制約事項（できないこともある）

#### 🟨 ワークフローファイル形式

ワークフローが記述されたJSONファイルには、 **API形式** と **UI形式** があり、VisualStudio Codeからは **API形式** のワークフローファイルを扱うことになる。ComfiUI Desktopで編集された **UI形式** のワークフローファイルは、予め以下の方法で **API形式** に変換しておく必要がある。また、サブグラフや Set/Get ノード、一部のカスタムノードはうまく変換できないケースもあるらしい。

- **方法A（確実）：** ComfyUI の画面で「Export (API)」を選んで保存します。
- **方法B（自動）：** UI 形式をスクリプトで API 形式に変換します。簡単なワークフローなら変換できますが、うまく変換できないこともあります。
