"""ComfyUI サーバーを Comfy Desktop なしで起動・停止する。

  python comfy_server.py start        # バックグラウンドで起動し、応答するまで待つ
  python comfy_server.py stop         # このスクリプトで起動したサーバーを止める
  python comfy_server.py status       # 稼働状況
  python comfy_server.py log [-n 40]  # ログの末尾

起動方法は Comfy Desktop の設定（%APPDATA%\\Comfy Desktop\\installations.json）から
読み取る。Desktop と同じ venv・モデルパス・INPUT/OUTPUT で起動する。
他のスクリプト（comfy_run.py など）は、サーバーが止まっていれば自動でこれを使って起動する
（環境変数 COMFY_AUTOSTART=0 で無効）。

環境変数:
  COMFY_INSTANCE   Desktop のインスタンス名（既定: morifuku）
  COMFY_URL        接続先（既定: http://127.0.0.1:8188）。ポートはここから取る
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from comfy_common import BASE_URL, ComfyError

INSTANCE = os.environ.get("COMFY_INSTANCE", "morifuku")
DESKTOP_DIR = Path(os.environ.get("APPDATA", "")) / "Comfy Desktop"
STATE_DIR = Path(__file__).resolve().parent / ".server"
PID_FILE = STATE_DIR / "pid"          # 拡張子なし: git 管理外
LOG_FILE = STATE_DIR / "comfyui.log"


# ---------------------------------------------------------------- 状態

def ping(timeout: float = 2) -> bool:
    try:
        with urllib.request.urlopen(BASE_URL + "/system_stats", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _pid_alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, errors="replace").stdout
    return f'"{pid}"' in out


def our_pid() -> int | None:
    """このスクリプトで起動し、まだ生きているサーバーの PID。"""
    try:
        pid = int(PID_FILE.read_text().strip())
    except (OSError, ValueError):
        return None
    if _pid_alive(pid):
        return pid
    PID_FILE.unlink(missing_ok=True)
    return None


def log_tail(n: int = 30) -> str:
    try:
        lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "(ログなし)"
    return "\n".join(lines[-n:])


# ---------------------------------------------------------------- 起動

def load_instance() -> dict:
    path = DESKTOP_DIR / "installations.json"
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise ComfyError(f"Comfy Desktop の設定を読めません: {path}（{e.strerror}）") from None
    for it in items:
        if it.get("name") == INSTANCE:
            return it
    names = ", ".join(it.get("name", "?") for it in items)
    raise ComfyError(f"インスタンス '{INSTANCE}' が見つかりません（あるもの: {names}）")


def build_command(inst: dict) -> tuple[list[str], Path]:
    root = Path(inst["installPath"])
    python = root / "ComfyUI" / ".venv" / "Scripts" / "python.exe"
    if not python.is_file():
        raise ComfyError(f"ComfyUI の Python が見つかりません: {python}")
    port = urllib.parse.urlparse(BASE_URL).port or 8188
    cmd = [str(python), "-s", str(Path("ComfyUI") / "main.py"),
           "--port", str(port), "--enable-assets"]
    cmd += shlex.split(inst.get("launchArgs") or "", posix=False)
    model_yaml = DESKTOP_DIR / "instance-model-paths" / f"{inst['id']}.yaml"
    if model_yaml.is_file():
        cmd += ["--extra-model-paths-config", str(model_yaml)]
    if inst.get("inputDir") and not inst.get("useSharedInput"):
        cmd += ["--input-directory", inst["inputDir"]]
    if inst.get("outputDir") and not inst.get("useSharedOutput"):
        cmd += ["--output-directory", inst["outputDir"]]
    return cmd, root


def spawn() -> int:
    inst = load_instance()
    cmd, cwd = build_command(inst)
    STATE_DIR.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items()
           if k != "ELECTRON_RUN_AS_NODE" and not k.startswith("VSCODE_")}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    base = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.CREATE_NO_WINDOW)
    with open(LOG_FILE, "w", encoding="utf-8") as log:
        log.write("> " + subprocess.list2cmdline(cmd) + "\n")
        log.flush()
        kw = dict(cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                  stderr=subprocess.STDOUT, close_fds=True)
        try:
            # 呼び出し元（VS Code のターミナル等）が終わっても道連れにならないよう job から抜ける
            p = subprocess.Popen(cmd, creationflags=base | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kw)
        except OSError:
            p = subprocess.Popen(cmd, creationflags=base, **kw)
    PID_FILE.write_text(str(p.pid))
    return p.pid


def wait_ready(pid: int, timeout: float = 900) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if ping():
            print(f"\rComfyUI 起動完了（{time.time() - t0:.0f} 秒）: {BASE_URL}      ", file=sys.stderr)
            return
        if not _pid_alive(pid):
            PID_FILE.unlink(missing_ok=True)
            raise ComfyError("ComfyUI が起動中に終了しました。ログの末尾:\n" + log_tail())
        print(f"\rComfyUI 起動待ち… {time.time() - t0:.0f} 秒", end="", file=sys.stderr, flush=True)
        time.sleep(2)
    raise ComfyError(f"{timeout:.0f} 秒待っても ComfyUI が応答しません（ログ: {LOG_FILE}）")


def ensure_running() -> None:
    """サーバーが応答しなければ起動して待つ。起動中のものがあればそれを待つ。"""
    if ping():
        return
    pid = our_pid()
    if pid is None:
        print(f"ComfyUI が動いていないので起動します（ログ: {LOG_FILE}）", file=sys.stderr)
        pid = spawn()
    wait_ready(pid)


# ---------------------------------------------------------------- コマンド

def cmd_start(a):
    if ping():
        pid = our_pid()
        print(f"すでに稼働中です: {BASE_URL}" + (f"（PID {pid}）" if pid else "（Desktop など別の起動元）"))
        return
    ensure_running()


def cmd_stop(a):
    pid = our_pid()
    if pid is None:
        if ping():
            print("稼働中のサーバーはこのスクリプトで起動したものではないので止めません"
                  "（Desktop から終了してください）")
        else:
            print("サーバーは動いていません")
        return
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    for _ in range(30):
        if not _pid_alive(pid):
            break
        time.sleep(0.5)
    PID_FILE.unlink(missing_ok=True)
    print(f"停止しました（PID {pid}）")


def cmd_status(a):
    pid = our_pid()
    if ping():
        print(f"稼働中: {BASE_URL}" + (f"（このスクリプトで起動 PID {pid}）" if pid else "（Desktop など別の起動元）"))
    elif pid:
        print(f"起動中（まだ応答なし）PID {pid}")
    else:
        print("停止中")


def cmd_log(a):
    print(log_tail(a.n))


def main():
    ap = argparse.ArgumentParser(description="ComfyUI サーバーの起動・停止")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start").set_defaults(fn=cmd_start)
    sub.add_parser("stop").set_defaults(fn=cmd_stop)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    p = sub.add_parser("log")
    p.add_argument("-n", type=int, default=40)
    p.set_defaults(fn=cmd_log)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    try:
        main()
    except ComfyError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
