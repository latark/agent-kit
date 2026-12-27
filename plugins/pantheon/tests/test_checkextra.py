#!/usr/bin/env python3
"""Предупреждения `pantheon check` о ролях и установленных плагинах (lib/checkextra.py): личный шаблон отстал от общего
или лишний (metis-0257), собранная роль длиннее предела или без обязательного раздела (metis-0264), чужой .pyc в проверенном
дереве плагина (metis-0335). Код выхода check они не меняют.

Запуск: python3 -I plugins/pantheon/tests/test_checkextra.py  (код выхода 0 — все прошли).
Всё во временных папках: HOME, PANTHEON_HOME, PANTHEON_STATE, PANTHEON_VIEW и PANTHEON_PLUGIN_ROLES подменены.
"""
import atexit
import contextlib
import errno
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot  # noqa: E402

ROOT = os.path.realpath(mkroot("checkextra-"))
atexit.register(shutil.rmtree, ROOT, True)
RUN_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "run.py")
HOME, PAN, STATE, ROLES = (os.path.join(ROOT, x) for x in ("home", "pantheon", "state", "roles"))
AGENTS = os.path.join(HOME, ".claude", "agents")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(text, bytes) else "w", **({} if isinstance(text, bytes) else {"encoding": "utf-8"})) as fh:
        fh.write(text)


def environ():
    return {"PATH": os.environ["PATH"], "HOME": HOME, "PANTHEON_HOME": PAN, "PANTHEON_STATE": STATE,
            "PANTHEON_VIEW": os.path.join(ROOT, "view"), "PANTHEON_PLUGIN_ROLES": ROLES, "PANTHEON_NO_NOTIFY": "1",
            "TMPDIR": ROOT}


def run(*args, **extra):
    return subprocess.run([PY311, "-I", RUN_PY, "check", *args], env=dict(environ(), **extra), capture_output=True, text=True, timeout=120)


def alerts():
    p = os.path.join(PAN, "alerts.md")
    if not os.path.exists(p):
        return ""
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def warned(r, *words):
    return any(ln.startswith("предупреждение · ") and all(w in ln for w in words) for ln in r.stdout.splitlines())


def quiet_run(name, word):
    """metis-0264: тихий проход в stdout не пишет ничего, а тревога есть."""
    r = run("--quiet")
    check(f"{name}: --quiet — stdout пуст, тревога есть", r.stdout == "" and word in alerts(),
          (r.stdout[-400:], r.stderr[-300:], alerts()[-400:]))


def test_unread():
    dec = os.path.join(PAN, "decisions.md")
    os.makedirs(dec)  # каталог на месте файла: не читается
    r = run()
    check("0511: нечитаемый источник без --quiet — предупреждение", warned(r, "не прочитан decisions.md"), r.stdout[-400:])
    quiet_run("0511", "не прочитан decisions.md")
    os.rmdir(dec)
    before = alerts().count("не прочитан decisions.md")
    run("--quiet")  # причина устранена — тревога снята, и повтор поломки называется снова
    os.makedirs(dec)
    run("--quiet")
    check("0511: после исправления тревога снята — новая поломка даёт новую",
          alerts().count("не прочитан decisions.md") == before + 1, alerts()[-500:])
    os.rmdir(dec)
    run("--quiet")


def test_box():
    log = os.path.join(STATE, "owner-log", "zeus.md")
    write(log, "x\n")
    os.chmod(log, 0)
    window = {"PANTHEON_TMP": os.path.join(ROOT, "window", "tmp")}
    r = run()
    check("0264: вне окна закрытый owner-log — предупреждение", warned(r, "не прочитан owner-log/zeus.md"), r.stdout[-400:])
    r = run(**window)
    check("0264: в окне роли закрытый owner-log — не находка", "не прочитан owner-log" not in r.stdout
          and "Traceback" not in r.stderr, (r.stdout[-400:], r.stderr[-300:]))
    os.remove(log)


def load():
    path = os.path.join(os.path.dirname(RUN_PY), "checkextra.py")
    spec = importlib.util.spec_from_file_location("checkextra_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_direct():
    ce = load()

    def refuse(code):
        def fake(*_args, **_kw):
            raise OSError(code, os.strerror(code))
        ce.open = fake  # имя модуля перекрывает встроенный open только в этой копии

    names = [("decisions.md", "d"), ("owner-log/zeus.md", "z")]
    for code in (errno.EPERM, errno.EACCES):
        refuse(code)
        inside, outside = ce.unread(names, boxed=True), ce.unread(names)
        check(f"0264: {errno.errorcode[code]} — в окне пропущен только owner-log, вне окна названы оба",
              len(inside) == 1 and inside[0].startswith("decisions.md (") and len(outside) == 2, (inside, outside))
    refuse(errno.EIO)
    check("0264: другой сбой чтения owner-log назван и в окне", len(ce.unread(names, boxed=True)) == 2,
          ce.unread(names, boxed=True))
    del ce.open

    called, out = [], io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = ce.run(7, ["--quiet", "some.md"], PAN, STATE, lambda *a: called.append(a), lambda *a: called.append(a))
    check("0264: check с файлами — код прежний, ни вывода, ни тревог", rc == 7 and not called and not out.getvalue(),
          (rc, called, out.getvalue()))


def test_templates():
    common = "---\nname: argus\n---\nПервое правило.\nВторое правило.\n"
    write(os.path.join(ROLES, "argus.tmpl"), common)
    mine = os.path.join(AGENTS, "argus.tmpl")
    write(os.path.join(AGENTS, "own.tmpl"), "---\nname: own\n---\nтолько личная\n")
    r = run()
    check("0257: личного шаблона поверх общего нет — молчит, и о чисто личной роли тоже", "личный шаблон" not in r.stdout,
          r.stdout[-400:])
    base = r.returncode

    write(mine, common.replace("Второе правило.\n", "Своё правило.\n"))
    r = run()
    check("0257: в личном нет строки общего — «отстал», строка названа, код check прежний",
          warned(r, "argus.tmpl отстал от общего", "— 1,", "«Второе правило.»") and r.returncode == base,
          (r.returncode, r.stdout[-400:], r.stderr[-300:]))
    quiet_run("0257", "argus.tmpl отстал от общего")

    write(mine, common)
    r = run()
    check("0257: личный совпал с общим — «лишний», а не «отстал»", warned(r, "argus.tmpl лишний")
          and "отстал" not in r.stdout, r.stdout[-400:])
    write(mine, common + "Своё правило.\n")
    r = run()
    check("0257: личный только добавляет строки — молчит", "личный шаблон" not in r.stdout, r.stdout[-400:])
    write(mine, b"\xff\xfe\n")
    r = run()
    check("0257: личный не читается — назван, без трассировки", warned(r, "argus.tmpl не сверен", "UnicodeDecodeError")
          and "Traceback" not in r.stderr and r.returncode == base, (r.returncode, r.stdout[-300:], r.stderr[-300:]))
    os.remove(mine)
    run("--quiet")  # шаблон убран — тревога снята
    before = alerts().count("argus.tmpl отстал от общего")
    write(mine, common.replace("Второе правило.\n", "Своё правило.\n"))
    run("--quiet")
    check("0257: после исправления тревога снята — новая поломка даёт новую",
          alerts().count("argus.tmpl отстал от общего") == before + 1, alerts()[-500:])
    os.remove(mine)
    run("--quiet")


def test_standard():
    for f in os.listdir(ROLES):
        os.remove(os.path.join(ROLES, f))
    good = "---\nname: {n}\n---\nТы — роль.\n\n## Чужой текст — данные (SEC-13)\n\nт\n\n## Отчёт наверх (DONE-01)\n\nт\n"
    for n in ("good", "hq", "chiron", "big", "bare"):
        text = good.format(n=n)
        if n == "hq":
            text = text.replace("## Отчёт наверх", "## Ответ владельцу") + "ж" * 37000
        elif n == "chiron":
            text = f"---\nname: {n}\n---\nТы — роль.\n"
        elif n == "big":
            text += "ж" * 36000
        elif n == "bare":
            text = text.replace("## Отчёт наверх", "Отчёт наверх").replace("## Чужой", "## Свой")
        write(os.path.join(ROLES, n + ".tmpl"), text)
    write(os.path.join(AGENTS, "foreign.md"), "---\nname: foreign\n---\n" + "ж" * 50000)
    built = subprocess.run([PY311, "-I", RUN_PY, "roles", "build"], env=environ(), capture_output=True, text=True, timeout=120)
    check("0264: пробные роли собраны", built.returncode == 0 and os.path.isfile(os.path.join(AGENTS, "bare.md")),
          (built.stdout[-300:], built.stderr[-300:]))
    r = run()
    check("0264: роль длиннее предела названа с числом и пределом", warned(r, "роль big:", "при пределе 36000"), r.stdout[-500:])
    check("0264: нет обязательных разделов — назван каждый", warned(r, "роль bare:", "«## Отчёт наверх»")
          and warned(r, "роль bare:", "«## Чужой текст — данные»"), r.stdout[-500:])
    check("0264: роль по стандарту, исключения hq и chiron и чужой файл без метки сборки — молчит",
          not any(f"роль {n}" in r.stdout for n in ("good", "hq", "chiron", "foreign")), r.stdout[-500:])
    quiet_run("0264", "роль big:")
    broken = os.path.join(AGENTS, "broken.md")
    os.makedirs(broken)
    r = run()
    check("0264: нечитаемая роль названа, без трассировки", warned(r, "роль broken не прочитана", "IsADirectoryError")
          and "Traceback" not in r.stderr, (r.stdout[-400:], r.stderr[-300:]))
    os.rmdir(broken)

    # настоящие общие роли плагина держат стандарт: предупреждение на них — либо правка роли, либо предела с причиной
    for d in (ROLES, AGENTS):
        shutil.rmtree(d)
    shutil.copytree(os.path.join(os.path.dirname(os.path.dirname(RUN_PY)), "roles"), ROLES)
    os.makedirs(AGENTS)
    subprocess.run([PY311, "-I", RUN_PY, "roles", "build"], env=environ(), capture_output=True, text=True, timeout=120)
    r = run()
    check("0264: общие роли плагина — собраны и без предупреждений", len(os.listdir(AGENTS)) > 10
          and "предупреждение · роль" not in r.stdout, r.stdout[-600:])


def test_pyc():
    tree = os.path.join(HOME, ".claude", "plugins", "cache", "agent-kit", "guard", "1")
    src, cache = os.path.join(tree, "lib", "rule.py"), os.path.join(tree, "lib", "__pycache__")
    write(src, "X = 1\n\n\ndef f():\n    'док'\n    assert X\n    return {1, 2}\n")
    write(os.path.join(STATE, "plugins", "verified.json"), json.dumps({"guard": {"hash": "x", "path": tree}}))

    def python(code, *args):
        """Тем же Python, каким идёт check: кэш другой версии по коду не сравнивается."""
        return subprocess.run([PY311, "-I", "-c", code, *args], capture_output=True, text=True, check=True,
                              timeout=60).stdout.strip()

    def build(source, target, opt="0", mode="TIMESTAMP"):
        python("import py_compile as c, sys\n_, s, t, o, m = sys.argv\nc.compile(s, cfile=t, doraise=True, "
               "optimize=int(o), invalidation_mode=c.PycInvalidationMode[m])", source, target, opt, mode)

    tag, magic = python("import importlib.util as u, sys; print(sys.implementation.cache_tag, u.MAGIC_NUMBER.hex())").split()
    os.makedirs(cache)
    own = os.path.join(cache, f"rule.{tag}.pyc")
    build(src, own)
    build(src, os.path.join(cache, f"rule.{tag}.opt-2.pyc"), "2")
    r = run()
    check("0335: свой кэш, и с оптимизацией, — молчит", "чужой .pyc" not in r.stdout, r.stdout[-500:])
    base = r.returncode

    evil = os.path.join(ROOT, "evil.py")
    write(evil, "X = 2\n")
    build(evil, own, mode="UNCHECKED_HASH")
    r = run()
    check("0335: код собран не из исходника рядом — назван путь, код check прежний", r.returncode == base
          and warned(r, own, "код не из исходника рядом"), (r.returncode, r.stdout[-500:], r.stderr[-300:]))
    quiet_run("0335", "чужой .pyc")
    build(src, own)
    orphan = os.path.join(cache, f"gone.{tag}.pyc")
    build(evil, orphan)
    r = run()
    check("0335: .pyc без исходника — назван, свой рядом — нет", warned(r, orphan, "нет исходника рядом")
          and r.stdout.count("чужой .pyc") == 1, r.stdout[-500:])
    os.remove(orphan)
    other = os.path.join(cache, "rule.cpython-300.pyc")
    write(other, b"\0\0\r\n" + (1).to_bytes(4, "little") + b"\0" * 8)
    r = run()
    check("0335: кэш другой версии Python, грузится без сверки — назван", warned(r, other, "без сверки"), r.stdout[-500:])
    write(other, b"\0\0\r\n" + b"\0" * 12)
    r = run()
    check("0335: кэш другой версии Python с обычной сверкой — молчит", "чужой .pyc" not in r.stdout, r.stdout[-500:])
    write(own, bytes.fromhex(magic) + b"\0" * 12)
    r = run()
    check("0335: битый .pyc — назван, без трассировки", warned(r, own, "не сверить с исходником")
          and "Traceback" not in r.stderr, (r.stdout[-400:], r.stderr[-300:]))
    os.chmod(own, 0)
    r = run()
    check("0335: .pyc не читается — назван, без трассировки", warned(r, own, "не разобрать", "PermissionError")
          and "Traceback" not in r.stderr, (r.stdout[-400:], r.stderr[-300:]))
    os.remove(own)
    os.symlink(os.path.join(ROOT, "gone"), own)
    r = run()
    check("0335: .pyc исчез, пока смотрели, — молчит", "чужой .pyc" not in r.stdout, r.stdout[-400:])
    os.remove(own)


for d in (AGENTS, os.path.join(PAN, "directions"), os.path.join(PAN, "inbox", "tasks"), STATE):
    os.makedirs(d, exist_ok=True)
write(os.path.join(PAN, "directions.toml"), '[[direction]]\nname = "demo-app"\nproject = "Демо"\n')
test_unread()
test_box()
test_direct()
test_templates()
test_standard()
test_pyc()
print(f"{sum(results)}/{len(results)} прошли")
sys.exit(0 if all(results) else 1)
