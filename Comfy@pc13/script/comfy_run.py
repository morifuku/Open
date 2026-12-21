"""API 形式のワークフローを実行する。

  python comfy_run.py WF.json
  python comfy_run.py WF.json --set 6.text="a cat in the snow" --seed random
  python comfy_run.py WF.json --set "Positive.text=夕焼けの海" --set 5.width=1024
  python comfy_run.py WF.json --set-file Prompt.text=prompts/heian.md  # 値をファイル (UTF-8) から読む
  python comfy_run.py WF.json --image 12=../INPUT/girl.jpg      # 画像をアップロードして LoadImage に設定
  python comfy_run.py WF.json --count 4 --seed random           # シードを変えて 4 回
  python comfy_run.py WF.json --no-wait                         # キューに入れるだけ
  python comfy_run.py WF.json --dry-run                         # 変更後の JSON を表示するだけ

NODE はノード ID か、タイトル（_meta.title）か class_type（どちらも一つに決まる場合）。
値は JSON として読めれば数値・真偽値などになり、それ以外は文字列になる。
"""
import argparse
import copy
import json
import sys
import time
import uuid
from pathlib import Path

from comfy_common import (ComfyError, WebSocket, find_node, get, load_workflow,
                          node_title, output_dir, post, set_input, set_seeds, upload_image)


def apply_file(wf, spec):
    """'NODE.input=ファイル' を適用する。中身は常に文字列として扱う。"""
    if "=" not in spec or "." not in spec.split("=", 1)[0]:
        raise ComfyError(f"--set-file の書式は NODE.input=ファイル です: {spec}")
    lhs, path = spec.split("=", 1)
    try:
        text = Path(path).read_text(encoding="utf-8-sig").strip()
    except OSError as e:
        raise ComfyError(f"ファイルを読めません: {path}（{e.strerror}）") from None
    except UnicodeDecodeError:
        raise ComfyError(f"UTF-8 で保存されていません: {path}") from None
    if not text:
        raise ComfyError(f"ファイルが空です: {path}")
    nid, name, _ = set_input(wf, f"{lhs}={text}")
    wf[nid]["inputs"][name] = text
    return nid, name, text


def apply_image(wf, spec):
    if "=" not in spec:
        raise ComfyError(f"--image の書式は NODE=画像ファイル または NODE.input=画像ファイル です: {spec}")
    lhs, path = spec.split("=", 1)
    node_key, name = (lhs.rsplit(".", 1) if "." in lhs else (lhs, "image"))
    nid = find_node(wf, node_key)
    if not Path(path).is_file():
        raise ComfyError(f"画像が見つかりません: {path}")
    uploaded = upload_image(path)
    wf[nid]["inputs"][name] = uploaded
    print(f"  画像 {nid}.{name} = {uploaded}")


def format_validation(e: ComfyError) -> str:
    """/prompt の 400 エラーを読みやすくする。"""
    d = e.data if isinstance(e.data, dict) else None
    if not d:
        return str(e)
    err = d.get("error") or {}
    lines = [f"ワークフローの検証に失敗しました: {err.get('message', '')} {err.get('details', '')}".rstrip()]
    for nid, ne in (d.get("node_errors") or {}).items():
        for x in ne.get("errors", []):
            details = x.get("details", "")
            if len(details) > 300:
                details = details[:300] + " ..."
            lines.append(f"  [{nid}] {ne.get('class_type')}: {x.get('message')} - {details}")
    return "\n".join(lines)


def collect_outputs(entry) -> list[dict]:
    files = []
    for nid, out in (entry.get("outputs") or {}).items():
        for key, items in out.items():
            if not isinstance(items, list):
                continue
            for it in items:
                if isinstance(it, dict) and "filename" in it:
                    files.append({"node": nid, **it})
    return files


def wait(prompt_id, client_id, wf, timeout):
    """WebSocket で進み具合を表示しながら完了を待つ。使えなければポーリング。"""
    ws = None
    try:
        ws = WebSocket(client_id)
    except Exception as e:
        print(f"  (進捗表示なしで待ちます: {e})")
    start = time.time()
    last_line = ""
    try:
        while time.time() - start < timeout:
            msg = ws.recv() if ws else None
            if msg:
                t, d = msg.get("type"), msg.get("data", {})
                if d.get("prompt_id") not in (None, prompt_id):
                    continue
                if t == "executing" and d.get("node"):
                    nid = d["node"]
                    name = node_title(wf[nid]) if nid in wf else nid
                    line = f"  実行中 [{nid}] {name}"
                    if line != last_line:
                        print("\r" + line.ljust(70))
                        last_line = line
                elif t == "progress":
                    v, m = d.get("value", 0), d.get("max", 1) or 1
                    bar = "#" * int(20 * v / m)
                    print(f"\r    {bar:20s} {v}/{m}", end="", flush=True)
                elif t == "execution_error":
                    print()
                    raise ComfyError(
                        f"実行エラー [{d.get('node_id')}] {d.get('node_type')}: "
                        f"{d.get('exception_message', '').strip()}")
                elif t == "execution_interrupted":
                    print()
                    raise ComfyError("中断されました")
                elif t in ("execution_success",) or (t == "executing" and d.get("node") is None
                                                       and d.get("prompt_id") == prompt_id):
                    break
                continue
            # WebSocket なし／タイムアウト時は履歴を確認
            h = get(f"/history/{prompt_id}")
            if h and prompt_id in h and h[prompt_id].get("status", {}).get("completed") is not None:
                break
            if not ws:
                time.sleep(2)
        else:
            raise ComfyError(f"{timeout} 秒以内に終わりませんでした（キューには残っています）")
    finally:
        if ws:
            ws.close()
    print()
    for _ in range(10):  # 履歴の書き込み待ち
        h = get(f"/history/{prompt_id}")
        if h and prompt_id in h:
            return h[prompt_id], time.time() - start
        time.sleep(0.5)
    raise ComfyError("履歴が取得できませんでした")


def main():
    ap = argparse.ArgumentParser(description="ComfyUI でワークフローを実行",
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__)
    ap.add_argument("workflow", help="API 形式のワークフロー JSON")
    ap.add_argument("--set", action="append", default=[], metavar="NODE.input=VALUE",
                    help="入力値を変更（何度でも指定可）")
    ap.add_argument("--set-file", action="append", default=[], metavar="NODE.input=FILE",
                    help="入力値をテキストファイル (UTF-8) から読み込む（何度でも指定可）")
    ap.add_argument("--image", action="append", default=[], metavar="NODE=FILE",
                    help="画像をアップロードしてノードに設定（既定の入力名は image）")
    ap.add_argument("--seed", help="seed/noise_seed をすべて変更（数値 または random）")
    ap.add_argument("--count", type=int, default=1, help="実行回数（--seed random と組み合わせる）")
    ap.add_argument("--no-wait", action="store_true", help="キューに入れたら終了")
    ap.add_argument("--timeout", type=int, default=3600, help="1 回あたりの最大待ち秒数")
    ap.add_argument("--dry-run", action="store_true", help="送信せず、変更後の JSON を表示")
    a = ap.parse_args()

    base = load_workflow(a.workflow)
    print(f"ワークフロー: {a.workflow}（{len(base)} ノード）")
    for spec in a.set:
        nid, name, v = set_input(base, spec)
        print(f"  設定 {nid}.{name} = {json.dumps(v, ensure_ascii=False)[:80]}")
    for spec in a.set_file:
        nid, name, v = apply_file(base, spec)
        print(f"  設定 {nid}.{name} = {json.dumps(v, ensure_ascii=False)[:80]}（{spec.split('=', 1)[1]}）")
    if not a.dry_run:
        for spec in a.image:
            apply_image(base, spec)

    outdir = output_dir()
    all_files = []
    for i in range(a.count):
        wf = copy.deepcopy(base)
        if a.seed:
            seed = "random" if (a.seed == "random") else str(int(a.seed) + i)
            for nid, k, s in set_seeds(wf, seed):
                print(f"  seed {nid}.{k} = {s}")
        if a.dry_run:
            print(json.dumps(wf, ensure_ascii=False, indent=2))
            continue
        client_id = uuid.uuid4().hex
        try:
            res = post("/prompt", {"prompt": wf, "client_id": client_id})
        except ComfyError as e:
            raise ComfyError(format_validation(e)) from None
        pid = res["prompt_id"]
        tag = f"[{i + 1}/{a.count}] " if a.count > 1 else ""
        print(f"{tag}キュー登録: {pid}（待ち {res.get('number')} 番）")
        if a.no_wait:
            continue
        entry, sec = wait(pid, client_id, wf, a.timeout)
        status = entry.get("status", {})
        if status.get("status_str") == "error":
            msgs = [m for m in status.get("messages", []) if m[0] == "execution_error"]
            d = msgs[0][1] if msgs else {}
            raise ComfyError(f"実行エラー [{d.get('node_id')}] {d.get('node_type')}: "
                             f"{d.get('exception_message', '').strip()}")
        files = collect_outputs(entry)
        print(f"{tag}完了（{sec:.1f} 秒）")
        for f in files:
            if f.get("type") == "output" and outdir:
                p = outdir / f.get("subfolder", "") / f["filename"]
                print(f"  出力: {p}")
            else:
                print(f"  出力({f.get('type')}): {f.get('subfolder', '')}/{f['filename']}")
        all_files += files
    if a.count > 1 and not a.no_wait and not a.dry_run:
        print(f"合計 {len(all_files)} ファイル")


if __name__ == "__main__":
    try:
        main()
    except ComfyError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n待つのをやめました（ジョブはキューに残っています。止めるなら comfy_queue.py interrupt）")
        sys.exit(130)
