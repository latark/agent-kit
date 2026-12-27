#!/usr/bin/env python3
"""scripts/bench.py --vs (metis-0797): две папки hooks меряются вперемешку, расхождение кодов выхода — код 1.

Запуск: python3 -I plugins/guard/tests/test_bench_vs.py  (код выхода 0 — все прошли)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.path.join(PLUGIN, "scripts", "bench.py")
results = []


def check(name, ok, info=""):
    results.append(bool(ok))
    print(("ok  " if ok else "FAIL") + " " + name + ("" if ok else f"\n     {str(info)[:800]}"))


def bench(*args):
    return subprocess.run([sys.executable, "-I", BENCH, *args], capture_output=True, text=True, timeout=600)


root = tempfile.mkdtemp(prefix="bench-vs-")
try:
    other = os.path.join(root, "hooks")
    shutil.copytree(os.path.join(PLUGIN, "hooks"), other, ignore=shutil.ignore_patterns("__pycache__"))
    out = os.path.join(root, "out.json")
    r = bench("--vs", other, "-n", "1", "--out", out)
    check("--vs с копией hooks → код 0 и разница в таблице", r.returncode == 0 and "разница" in r.stdout,
          (r.returncode, r.stdout[-300:], r.stderr[-500:]))
    res = {}
    if os.path.exists(out):
        with open(out, encoding="utf-8") as fh:
            res = json.load(fh)
    rows = [v for hs in res.get("hooks", {}).values() for v in hs.values()]
    check("--vs: у каждой строки замер обеих папок, папка названа",
          res.get("vs_dir") == other and bool(rows) and all(v.get("vs", {}).get("codes") == v["codes"] for v in rows),
          (res.get("vs_dir"), rows[:2]))
    with open(os.path.join(other, "guard.py"), "w", encoding="utf-8") as fh:
        fh.write("import sys\nsys.exit(2)\n")
    r = bench("--vs", other, "-n", "1")
    check("--vs: другая папка отвечает другим кодом → код 1 с причиной",
          r.returncode == 1 and "коды выхода папок разошлись" in r.stderr, (r.returncode, r.stderr[-500:]))
    os.remove(os.path.join(other, "guard.py"))
    r = bench("--vs", other, "-n", "1")
    check("--vs: в папке нет guard.py → отказ до замера", r.returncode == 1 and "нет guard.py" in r.stderr
          and "опора" not in r.stdout, (r.returncode, r.stderr[-500:]))
    r = bench("--hookd", "--vs", other)
    check("--hookd вместе с --vs → отказ", r.returncode == 1 and "вместе не меряются" in r.stderr, r.stderr[-300:])
finally:
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{sum(results)} из {len(results)} прошли")
sys.exit(0 if results and all(results) else 1)
