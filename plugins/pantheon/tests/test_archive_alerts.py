#!/usr/bin/env python3
"""metis-1467: ротация alerts.md в `pantheon archive` держит файл малым (alerts_split в lib/archive.py).

alerts.md шифрует git-crypt, и каждый коммит кладёт в .git файл целиком: при сроке 30 дней файл был 2,2 МБ.
Запуск: python3 -I plugins/pantheon/tests/test_archive_alerts.py  (код выхода 0 — все прошли)
- строки старше 7 дней уходят в archive/alerts-ГГГГ-ММ.md, строки за 7 дней остаются; шапка без даты остаётся;
- остаток больше 150 КБ — уходят самые старые, пока файл не уложится, порядок строк не меняется;
- строки моложе суток не уходят и при потоке тревог больше предела;
- справка `pantheon archive` и шапка нового alerts.md называют срок и предел из констант (metis-1500);
- недельные строки («без вашего слова» — обзор Зевса, «что ушло … откат» с owner/repo#N — шлюз слияния) предел не
  уносит, только срок 7 дней; «откат» без ссылки на PR — обычная строка;
Мутанты внутри теста (подмена исходника): срок 30 дней, без предела, без защиты суток, новые первыми, недельные не
держит, без каждого из двух признаков, откат без ссылки PR — набор краснеет.
"""
import importlib
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311  # noqa: E402,F401  — Python 3.11+ и PANTHEON_TEST=1

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="archive-alerts-"))
tempfile.tempdir = ROOT
os.environ["TMPDIR"] = ROOT
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
T0 = 1_792_800_000
DAY = 86400
HEAD = "# Тревоги\n\nТолько дописывание.\n\n"
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{str(detail)[:800]}]"))


def env(tag):
    d = os.path.join(ROOT, tag)
    for k, sub in (("HOME", "home"), ("PANTHEON_HOME", "pantheon"), ("PANTHEON_STATE", "state")):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
        os.environ[k] = os.path.join(d, sub)
    os.environ.pop("PANTHEON_DRYRUN", None)
    os.environ["PANTHEON_NOW"] = str(T0)


def line(age, text, pad=0):
    return f"{datetime.fromtimestamp(T0 - age).strftime('%Y-%m-%d %H:%M')} · watch · {text}{'x' * pad}\n"


def rotate(P, body):
    """alerts.md = HEAD + body, проход `pantheon archive` → (alerts.md, текст всех archive/alerts-*.md)."""
    p = os.path.join(P.PANTHEON, "alerts.md")
    arch = os.path.join(P.PANTHEON, "archive")
    shutil.rmtree(arch, ignore_errors=True)
    open(p, "w", encoding="utf-8").write(HEAD + "".join(body))
    P.archive()
    moved = "".join(open(os.path.join(arch, f), encoding="utf-8").read()
                    for f in sorted(os.listdir(arch)) if f.startswith("alerts-")) if os.path.isdir(arch) else ""
    return open(p, encoding="utf-8").read(), moved


def cases(P, out):
    # metis-1500: справка и шапка нового alerts.md называют срок и предел из констант
    want = (f"{P.ALERTS_KEEP_DAYS} дней", f"{P.ALERTS_MAX_BYTES // 1000} КБ")
    about = [ln for ln in P.__doc__.splitlines() if ln.startswith("  pantheon archive ")]
    out("справка `pantheon archive`: срок и предел тревог — из констант, «30» нет",
        len(about) == 1 and all(w in about[0] for w in want) and "30" not in about[0], about)
    P.alert("проба шапки", "watch")
    p = os.path.join(P.PANTHEON, "alerts.md")
    head = open(p, encoding="utf-8").read().split("\n\n")[1] if os.path.exists(p) else ""
    out("шапка нового alerts.md: срок и предел — из констант, «30 дней» нет",
        all(w in head for w in want) and "30 дней" not in head, head)

    al, moved = rotate(P, [line(10 * DAY, "десять дней"), line(8 * DAY + 3600, "восемь дней"),
                           line(6 * DAY, "шесть дней"), line(3600, "час назад")])
    out("срок: старше 7 дней ушло в архив, за 7 дней осталось, шапка цела",
        al.startswith(HEAD) and "десять дней" not in al and "восемь дней" not in al and "шесть дней" in al
        and "час назад" in al and "десять дней" in moved and "восемь дней" in moved, al)

    # 5 дней по ~40 КБ (2–6 дней назад) и 20 КБ за последние сутки: 220 КБ при пределе 150 КБ
    body = [line(d * DAY + k, f"д{d}-{k} ", 390) for d in (6, 5, 4, 3, 2) for k in range(100)]
    body += [line(3600 + k, f"свежая-{k} ", 390) for k in range(50)]
    al, moved = rotate(P, body)
    size = len(al.encode("utf-8"))
    out("предел: файл уложился в 150 КБ, ушли самые старые дни", size <= 150_000 and "д6-" not in al
        and "д5-" not in al and "д2-" in al and "д6-0 " in moved, size)
    kept = [ln for ln in al.splitlines() if " · watch · " in ln]
    out("предел: свежие сутки целы, порядок строк прежний",
        all(f"свежая-{k} " in al for k in range(50)) and kept == [ln.rstrip("\n") for ln in body if ln.rstrip("\n") in kept]
        and len(kept) + len([ln for ln in moved.splitlines() if ln]) == len(body), len(kept))

    # недельные строки (вариант Б argus): «без вашего слова» (обзор недели Зевса, roles/hq.tmpl) и «что ушло … откат»
    # товарного PR (guard merge_gate._alert_ok) 5 дней назад при переполнении предела остаются, обычные того же дня — уходят
    body = [line(5 * DAY + 7200, "запуск hestia без вашего слова в его окне за 15 мин"),
            line(5 * DAY + 7100, "что ушло: acme/shop#42 — новая форма заявки, откат — git revert abc123")]
    body.append(line(5 * DAY + 7000, "откат сессии без ссылки на PR — обычная"))
    body += [line(5 * DAY + k, f"д5-{k} ", 390) for k in range(100)]
    body += [line(d * DAY + k, f"д{d}-{k} ", 390) for d in (4, 3, 2) for k in range(100)]
    body += [line(3600 + k, f"свежая-{k} ", 390) for k in range(50)]
    al, moved = rotate(P, body)
    out("недельные: «без вашего слова» и «что ушло … откат» 5 дней назад остались сверх предела",
        "без вашего слова" in al and "acme/shop#42" in al and "без вашего слова" not in moved
        and "shop#42" not in moved, moved[:300])
    out("недельные: обычные строки того же дня при переполнении ушли",
        "д5-0 " not in al and "д5-0 " in moved and "откат сессии без ссылки" in moved and len(al.encode("utf-8")) <= 150_000, len(al.encode("utf-8")))
    al, moved = rotate(P, [line(9 * DAY, "старый запуск без вашего слова"),
                           line(9 * DAY, "что ушло: latark/x#7, откат — revert")])
    out("недельные: старше 7 дней уходят по сроку", "без вашего слова" not in al and "x#7" not in al
        and "старый запуск" in moved and "x#7" in moved, al)

    # поток: за сутки 200 КБ — больше предела; старше суток уходит, сутки остаются целиком
    body = [line(2 * DAY + k, f"вчера-{k} ", 390) for k in range(20)]
    body += [line(DAY - 600 - k, f"поток-{k} ", 390) for k in range(500)]
    al, moved = rotate(P, body)
    out("поток: строки моложе суток не уходят и сверх предела, старше суток — ушли",
        all(f"поток-{k} " in al for k in range(500)) and "вчера-" not in al and "вчера-19 " in moved,
        len(al.encode("utf-8")))


def run(lib, tag):
    """Случаи на lib/ (настоящей или копии с мутантом) → [(имя, ок, подробность)]."""
    env(tag)
    sys.path.insert(0, lib)
    P = importlib.import_module("pantheon")
    got = []

    def out(name, ok, detail=""):
        got.append((name, ok, detail))
    cases(P, out)
    return got


MUTANTS = {
    "справка врёт о сроке": ("pantheon.py", "доски и тревоги старше 7 дней, тревоги и сверх 150 КБ",
                             "доски старше 7 дней и тревоги старше 30"),
    "шапка врёт о сроке": ("pantheon.py", "старше 7 дней и сверх 150 КБ уносит", "старше 30 дней уносит"),
    "срок 30 дней": ("archive.py", "ALERTS_KEEP_DAYS = 7\n", "ALERTS_KEEP_DAYS = 30\n"),
    "без предела": ("archive.py", "ALERTS_MAX_BYTES = 150_000\n", "ALERTS_MAX_BYTES = 10**12\n"),
    "без защиты суток": ("archive.py", " or t - stamps[i].timestamp() < ALERTS_MIN_KEEP:", ":"),
    "новые первыми": ("archive.py", "key=lambda i: (stamps[i], i))", "key=lambda i: (stamps[i], i), reverse=True)"),
    "недельные не держит": ("archive.py", " and not alert_weekly(lines[i])), key", "), key"),
    "без «без вашего слова»": ("archive.py", "return ALERT_NO_WORD in low or (", "return (False) or ("),
    "без строки отката": ("archive.py", " or (\"откат\" in low and bool(ALERT_PR_REF.search(ln)))", ""),
    "откат без ссылки PR": ("archive.py", "(\"откат\" in low and bool(ALERT_PR_REF.search(ln)))", "(\"откат\" in low)"),
}


def mutant(name):
    """Копия lib/ с подменой исходника; прогон случаев в отдельном процессе → код выхода (не 0 — мутант убит)."""
    fname, old, new = MUTANTS[name]
    lib = os.path.join(ROOT, "lib-" + str(sorted(MUTANTS).index(name)))
    shutil.copytree(LIB, lib, ignore=shutil.ignore_patterns("__pycache__"))
    src = open(os.path.join(lib, fname), encoding="utf-8").read()
    if old not in src:
        return None
    open(os.path.join(lib, fname), "w", encoding="utf-8").write(src.replace(old, new))
    r = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "--lib", lib], capture_output=True,
                       text=True, timeout=120)
    return r.returncode


def main():
    if sys.argv[1:2] == ["--lib"]:
        got = run(sys.argv[2], "mut")
        for name, ok, _ in got:
            print(("ok   " if ok else "FAIL ") + name)
        return 0 if all(ok for _, ok, _ in got) else 1
    try:
        for name, ok, detail in run(LIB, "real"):
            check(name, ok, detail)
        for name in MUTANTS:
            rc = mutant(name)
            check(f"мутант «{name}» убит (случаи краснеют)", rc not in (None, 0), f"код {rc}; None — подмена не нашлась")
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} ok")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
