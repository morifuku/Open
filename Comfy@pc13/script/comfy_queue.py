"""キューの確認と操作。

  python comfy_queue.py                 # 一覧
  python comfy_queue.py interrupt       # 実行中のジョブを中断
  python comfy_queue.py clear           # 待ちジョブをすべて削除
  python comfy_queue.py delete ID ...   # 指定した待ちジョブを削除
  python comfy_queue.py cancel-all      # 待ちを全削除して実行中も中断
  python comfy_queue.py free            # キャッシュと VRAM を解放（モデルもアンロード）
"""
import argparse
import sys

import comfy_common
from comfy_common import ComfyError, get, post

comfy_common.AUTOSTART = False  # キュー操作のためだけに起動はしない


def summarize(prompt: dict) -> str:
    classes = [n.get("class_type", "?") for n in prompt.values()]
    outs = [c for c in classes if c.startswith(("Save", "Preview", "VHS_VideoCombine"))]
    return f"{len(classes)} ノード" + (f" / 出力: {', '.join(sorted(set(outs)))}" if outs else "")


def show():
    q = get("/queue")
    run, pend = q["queue_running"], sorted(q["queue_pending"], key=lambda x: x[0])
    if not run and not pend:
        print("キューは空です")
        return
    for label, items in (("実行中", run), ("待ち", pend)):
        for it in items:
            print(f"[{label}] #{it[0]}  {it[1]}  {summarize(it[2])}")


def main():
    ap = argparse.ArgumentParser(description="ComfyUI のキュー操作")
    ap.add_argument("cmd", nargs="?", default="list",
                    choices=["list", "interrupt", "clear", "delete", "cancel-all", "free"])
    ap.add_argument("ids", nargs="*", help="delete で消す prompt_id")
    ap.add_argument("--keep-models", action="store_true",
                    help="free でモデルはアンロードせずキャッシュだけ解放")
    a = ap.parse_args()

    if a.cmd == "list":
        show()
    elif a.cmd == "interrupt":
        post("/interrupt")
        print("実行中のジョブを中断しました")
    elif a.cmd == "clear":
        post("/queue", {"clear": True})
        print("待ちジョブをすべて削除しました")
    elif a.cmd == "delete":
        if not a.ids:
            ap.error("delete には prompt_id を指定してください")
        post("/queue", {"delete": a.ids})
        print(f"{len(a.ids)} 件を削除しました")
    elif a.cmd == "cancel-all":
        post("/queue", {"clear": True})
        post("/interrupt")
        print("待ちジョブを削除し、実行中のジョブを中断しました")
    elif a.cmd == "free":
        post("/free", {"unload_models": not a.keep_models, "free_memory": True})
        print("メモリ解放を要求しました" + ("（モデルは残す）" if a.keep_models else "（モデルもアンロード）"))


if __name__ == "__main__":
    try:
        main()
    except ComfyError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
