"""ComfyUI の状態を表示する。

  python comfy_status.py          # 概要
  python comfy_status.py --json   # system_stats をそのまま出力
"""
import argparse
import json
import sys

import comfy_common
from comfy_common import BASE_URL, ComfyError, fmt_bytes, get

comfy_common.AUTOSTART = False  # 状態確認では起動しない


def main():
    ap = argparse.ArgumentParser(description="ComfyUI の状態を表示")
    ap.add_argument("--json", action="store_true", help="system_stats を JSON で出力")
    args = ap.parse_args()

    from comfy_server import our_pid, ping
    if not ping(timeout=5):
        pid = our_pid()
        print(f"ComfyUI  : {BASE_URL}  " + (f"起動中（まだ応答なし）PID {pid}" if pid else "停止中"))
        print("           python comfy_server.py start で起動（comfy_run.py などは自動で起動します）")
        sys.exit(1)
    stats = get("/system_stats", timeout=5)
    if args.json:
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return
    s = stats["system"]
    q = get("/queue")
    argv = s.get("argv", [])

    def arg(name):
        return argv[argv.index(name) + 1] if name in argv else "(既定)"

    print(f"ComfyUI  : {BASE_URL}  稼働中")
    print(f"Version  : ComfyUI {s.get('comfyui_version')} / PyTorch {s.get('pytorch_version')}"
          f" / Python {s.get('python_version', '').split()[0]}")
    print(f"RAM      : 空き {fmt_bytes(s['ram_free'])} / {fmt_bytes(s['ram_total'])}")
    for d in stats.get("devices", []):
        used = d["vram_total"] - d["vram_free"]
        print(f"GPU      : {d['name']}")
        print(f"VRAM     : 使用 {fmt_bytes(used)} / {fmt_bytes(d['vram_total'])}"
              f"（torch 確保 {fmt_bytes(d.get('torch_vram_total', 0))}）")
    print(f"Input    : {arg('--input-directory')}")
    print(f"Output   : {arg('--output-directory')}")
    print(f"Queue    : 実行中 {len(q['queue_running'])} / 待ち {len(q['queue_pending'])}")
    for item in q["queue_running"]:
        print(f"  実行中 : {item[1]}")


if __name__ == "__main__":
    try:
        main()
    except ComfyError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
