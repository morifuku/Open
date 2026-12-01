"""ワークフロー・モデル・ノードの情報を調べる。

  python comfy_info.py workflow FILE.json      # 変更できる入力の一覧（--set の指定に使う）
  python comfy_info.py models                  # モデルフォルダの一覧
  python comfy_info.py models loras            # フォルダ内のモデル
  python comfy_info.py nodes [検索語]           # ノード名の検索
  python comfy_info.py node KSampler           # ノードの入力と選択肢
"""
import argparse
import json
import sys
import urllib.parse

from comfy_common import ComfyError, get, load_workflow, node_title


def short(v, width=70) -> str:
    s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else repr(v)
    s = s.replace("\n", "\\n")
    return s if len(s) <= width else s[: width - 3] + "..."


def cmd_workflow(a):
    wf = load_workflow(a.file)
    for nid in sorted(wf, key=lambda k: (len(k), k)):
        n = wf[nid]
        title = node_title(n)
        label = f"{title}  ({n['class_type']})" if title != n["class_type"] else title
        print(f"[{nid}] {label}")
        for k, v in n.get("inputs", {}).items():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[1], int):
                if a.links:
                    print(f"      {k} <- [{v[0]}] の出力 {v[1]}")
                continue
            print(f"    {nid}.{k} = {short(v)}")


def cmd_models(a):
    if not a.folder:
        for f in get("/models"):
            print(f)
        return
    items = get("/models/" + urllib.parse.quote(a.folder))
    for m in items:
        print(m)
    if not items:
        print(f"({a.folder} は空です)")


def cmd_nodes(a):
    info = get("/object_info", timeout=120)
    q = (a.query or "").lower()
    rows = []
    for name, d in info.items():
        disp = d.get("display_name") or name
        cat = d.get("category", "")
        if q and q not in name.lower() and q not in disp.lower() and q not in cat.lower():
            continue
        rows.append((cat, name, disp))
    for cat, name, disp in sorted(rows):
        print(f"{name:45s} {disp if disp != name else '':35s} [{cat}]")
    print(f"-- {len(rows)} 件")


def cmd_node(a):
    info = get("/object_info/" + urllib.parse.quote(a.name), timeout=60)
    if a.name not in info:
        raise ComfyError(f"ノード '{a.name}' はありません（nodes で検索できます）")
    d = info[a.name]
    disp = d.get("display_name")
    print(f"{a.name}" + (f"  ({disp})" if disp and disp != a.name else "") + f"  [{d.get('category')}]")
    if d.get("description"):
        print(f"  {d['description']}")
    for group in ("required", "optional"):
        for k, spec in (d.get("input", {}).get(group) or {}).items():
            typ = spec[0] if spec else "?"
            opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
            if isinstance(typ, list):
                shown = typ if len(typ) <= 12 else typ[:12] + [f"... 他 {len(typ) - 12} 件"]
                desc = "選択: " + ", ".join(map(str, shown))
            elif typ == "COMBO" and "options" in opts:
                o = opts["options"]
                desc = "選択: " + ", ".join(map(str, o[:12])) + (f" ... 他 {len(o) - 12} 件" if len(o) > 12 else "")
            else:
                desc = typ
                extra = {x: opts[x] for x in ("default", "min", "max", "step") if x in opts}
                if extra:
                    desc += "  " + " ".join(f"{x}={v}" for x, v in extra.items())
            print(f"  {'*' if group == 'required' else ' '} {k}: {desc}")
    outs = d.get("output", [])
    names = d.get("output_name", outs)
    print("  出力: " + ", ".join(f"{i}:{n}" for i, n in enumerate(names)))


def main():
    ap = argparse.ArgumentParser(description="ComfyUI の情報を調べる")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("workflow", help="API 形式ワークフローの入力一覧")
    p.add_argument("file")
    p.add_argument("--links", action="store_true", help="ノード間の接続も表示")
    p.set_defaults(fn=cmd_workflow)
    p = sub.add_parser("models", help="モデル一覧")
    p.add_argument("folder", nargs="?")
    p.set_defaults(fn=cmd_models)
    p = sub.add_parser("nodes", help="ノード検索")
    p.add_argument("query", nargs="?")
    p.set_defaults(fn=cmd_nodes)
    p = sub.add_parser("node", help="ノードの入力仕様")
    p.add_argument("name")
    p.set_defaults(fn=cmd_node)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    try:
        main()
    except ComfyError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
