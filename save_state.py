# -*- coding: utf-8 -*-
"""Durum dosyasını, diğer workflow'ların değişikliklerini ezmeden commit'ler."""
import json
import subprocess
import sys

def git(*args, check=True):
    return subprocess.run(["git", *args], check=check, capture_output=True, text=True, encoding="utf-8")

def progress(s):
    return (s.get("status") in ("sl", "tp3", "expired"), sum(s.get("notified", {}).values()))

def merge(base, local, remote):
    if isinstance(local, dict):  # alerts_state.json
        return {k: max(local.get(k, 0), remote.get(k, 0)) for k in {*local, *remote}}
    b = {s["id"] for s in base}
    l = {s["id"]: s for s in local}
    out = {s["id"]: s for s in remote if s["id"] in l or s["id"] not in b}  # bizim sildiklerimiz geri gelmesin
    for i, s in l.items():
        if i in out:
            out[i] = max(s, out[i], key=progress)
        elif i not in b:
            out[i] = s
    return list(out.values())

def main(path):
    with open(path, encoding="utf-8") as f: local = json.load(f)
    base = json.loads(git("show", f"HEAD:{path}").stdout)
    for _ in range(5):
        git("fetch", "origin", "main")
        git("reset", "--hard", "origin/main")
        with open(path, encoding="utf-8") as f: remote = json.load(f)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(merge(base, local, remote), f, ensure_ascii=False, indent=2)
        git("add", path)
        if git("diff", "--staged", "--quiet", check=False).returncode == 0: return
        git("commit", "-m", f"bot: {path} güncellendi")
        if git("push", "origin", "HEAD:main", check=False).returncode == 0: return
    sys.exit("push başarısız")

if __name__ == "__main__":
    main(sys.argv[1])
