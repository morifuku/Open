"""ComfyUI API の共通処理（標準ライブラリのみ）。

接続先は環境変数 COMFY_URL で変更できる（既定: http://127.0.0.1:8188）。
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import random
import socket
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

BASE_URL = os.environ.get("COMFY_URL", "http://127.0.0.1:8188").rstrip("/")

# Windows のコンソールでも日本語を出せるようにする
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass


class ComfyError(RuntimeError):
    def __init__(self, msg: str, data=None):
        super().__init__(msg)
        self.data = data  # HTTP エラー時のレスポンス（JSON なら dict）


# ---------------------------------------------------------------- HTTP

# 接続できないとき ComfyUI を自動起動するか（comfy_server.py を使う）。
# 状態確認やキュー操作のスクリプトは False にする。環境変数 COMFY_AUTOSTART=0 で全体を無効化。
AUTOSTART = os.environ.get("COMFY_AUTOSTART", "1") != "0"
_autostart_tried = False


def _is_local() -> bool:
    return urllib.parse.urlparse(BASE_URL).hostname in ("127.0.0.1", "localhost", "::1")


def _request(method: str, path: str, data: bytes | None = None,
             headers: dict | None = None, timeout: float = 30):
    global _autostart_tried
    req = urllib.request.Request(BASE_URL + path, data=data, method=method,
                                 headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            data = json.loads(detail)
        except json.JSONDecodeError:
            data = None
        raise ComfyError(f"HTTP {e.code} {method} {path}\n{detail}", data) from None
    except (urllib.error.URLError, ConnectionError, socket.timeout) as e:
        if AUTOSTART and _is_local() and not _autostart_tried:
            _autostart_tried = True
            from comfy_server import ensure_running, ping
            if not ping():  # 稼働中のタイムアウトでは再送しない（/prompt の二重登録を防ぐ）
                ensure_running()
                return _request(method, path, data, headers, timeout)
        raise ComfyError(
            f"ComfyUI に接続できません ({BASE_URL}): {e}\n"
            "python comfy_server.py start で起動してください。") from None
    if not body:
        return None
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return body.decode("utf-8", "replace")


def get(path: str, timeout: float = 30):
    return _request("GET", path, timeout=timeout)


def post(path: str, payload=None, timeout: float = 30):
    data = json.dumps(payload if payload is not None else {}).encode()
    return _request("POST", path, data, {"Content-Type": "application/json"}, timeout)


def upload_image(path: str | Path, overwrite: bool = True) -> str:
    """画像を ComfyUI の input フォルダへアップロードし、ノードに渡す名前を返す。"""
    p = Path(path)
    boundary = uuid.uuid4().hex
    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\n'
        f'{"true" if overwrite else "false"}\r\n'.encode(),
        f'--{boundary}\r\nContent-Disposition: form-data; name="image"; '
        f'filename="{p.name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode(),
        p.read_bytes(), f"\r\n--{boundary}--\r\n".encode(),
    ]
    res = _request("POST", "/upload/image", b"".join(parts),
                   {"Content-Type": f"multipart/form-data; boundary={boundary}"}, 120)
    name = res["name"]
    return f'{res["subfolder"]}/{name}' if res.get("subfolder") else name


def output_dir() -> Path | None:
    """起動引数 --output-directory から出力フォルダを得る。"""
    try:
        argv = get("/system_stats")["system"]["argv"]
    except Exception:
        return None
    if "--output-directory" in argv:
        return Path(argv[argv.index("--output-directory") + 1])
    return None


# ---------------------------------------------------------------- workflow

def load_workflow(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        wf = json.load(f)
    if isinstance(wf, dict) and "nodes" in wf and "links" in wf:
        raise ComfyError(
            f"{path} は UI 形式のワークフローです。\n"
            "ComfyUI の画面で ワークフロー > エクスポート (API) で保存したファイルを使ってください。")
    if not isinstance(wf, dict) or not all(
            isinstance(v, dict) and "class_type" in v for v in wf.values()):
        raise ComfyError(f"{path} は API 形式のワークフローではありません。")
    return wf


def node_title(node: dict) -> str:
    return (node.get("_meta") or {}).get("title") or node["class_type"]


def find_node(wf: dict, key: str) -> str:
    """ノード ID、またはタイトル／class_type（完全一致）からノード ID を探す。"""
    if key in wf:
        return key
    hits = [nid for nid, n in wf.items() if node_title(n) == key]
    if not hits:
        hits = [nid for nid, n in wf.items() if n["class_type"] == key]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise ComfyError(f"ノード '{key}' が見つかりません（comfy_info.py workflow で確認できます）")
    raise ComfyError(f"'{key}' に当たるノードが複数あります: {', '.join(hits)}。ID で指定してください。")


def parse_value(text: str):
    """JSON として読めればその値（数値・真偽・リストなど）、だめなら文字列。"""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def set_input(wf: dict, spec: str):
    """'NODE.input=value' を適用する。NODE は ID かタイトル。"""
    if "=" not in spec or "." not in spec.split("=", 1)[0]:
        raise ComfyError(f"--set の書式は NODE.input=value です: {spec}")
    lhs, value = spec.split("=", 1)
    node_key, name = lhs.rsplit(".", 1)
    nid = find_node(wf, node_key)
    inputs = wf[nid].setdefault("inputs", {})
    if isinstance(inputs.get(name), list):
        raise ComfyError(f"{nid}.{name} は他のノードとつながっている入力なので変更できません")
    if name not in inputs:
        print(f"注意: {nid}.{name} はワークフローにない入力です（新しく追加します）", file=sys.stderr)
    inputs[name] = parse_value(value)
    return nid, name, inputs[name]


SEED_KEYS = ("seed", "noise_seed")


def set_seeds(wf: dict, seed: str) -> list[tuple[str, str, int]]:
    """seed/noise_seed 入力（つながっていないもの）をすべて書き換える。"""
    changed = []
    for nid, n in wf.items():
        for k in SEED_KEYS:
            v = n.get("inputs", {}).get(k)
            if v is None or isinstance(v, list):
                continue
            s = random.randint(0, 2**50) if seed == "random" else int(seed)
            n["inputs"][k] = s
            changed.append((nid, k, s))
    return changed


# ---------------------------------------------------------------- websocket（最小実装）

class WebSocket:
    """ComfyUI の /ws を読むだけの最小 WebSocket クライアント。"""

    def __init__(self, client_id: str, timeout: float = 5):
        u = urllib.parse.urlparse(BASE_URL)
        host, port = u.hostname, u.port or 80
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET /ws?clientId={client_id} HTTP/1.1\r\nHost: {host}:{port}\r\n"
               "Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1024)
            if not chunk:
                raise ComfyError("WebSocket のハンドシェイクに失敗しました")
            head += chunk
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ComfyError("WebSocket のハンドシェイクに失敗しました")
        self.buf = head.split(b"\r\n\r\n", 1)[1]

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("WebSocket が切断されました")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send(self, opcode: int, payload: bytes = b""):
        mask = os.urandom(4)
        head = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(head + mask + masked)

    def recv(self):
        """テキストメッセージ（dict）を返す。バイナリ（プレビュー画像）は読み飛ばす。
        タイムアウト時は None。"""
        while True:
            try:
                b1, b2 = self._read(2)
            except socket.timeout:
                return None
            opcode, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 1:
                return json.loads(data)
            if opcode == 8:
                raise ConnectionError("WebSocket が閉じられました")
            if opcode == 9:
                self._send(10, data)

    def close(self):
        try:
            self._send(8)
            self.sock.close()
        except Exception:
            pass


def fmt_bytes(n: float) -> str:
    return f"{n / 1024**3:.1f} GB"
