#!/usr/bin/env python3
"""Архив уборки копий STATE/wt-archive: что в него попадает, сколько хранится и что бывает, когда git молчит
(metis-1654, metis-1649).

Запуск: python3.14 -I plugins/pantheon/tests/test_wt_archive.py  (код выхода 0 — все прошли)
Обвязка (репозиторий, копия, возраст) — из test_wt_cleanup.py: всё во временных папках. Значения .env* — подставные.
"""
import os
import stat
import sys
import tarfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_wt_cleanup as C  # noqa: E402  — repo, copy, age, in_process; Env и check — из test_watch

W, T0, check = C.W, C.T0, C.check
H4 = 4 * 3600


def put(base, rel, text="x\n", mode=None):
    p = os.path.join(base, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        fh.write(text)
    if mode is not None:
        os.chmod(p, mode)


def env_writable(base):
    """В песочнице outside запись /.env* закрыта: тогда проверки с такими файлами пропускаются с пометкой."""
    try:
        put(base, ".env.probe")
        os.remove(os.path.join(base, ".env.probe"))
        return True
    except PermissionError:
        print("пропущено: песочница закрывает .env*")
        return False


def project(ignore, signs=()):
    """Репозиторий с .gitignore и файлами сборщиков signs в основной ветке."""
    e, folder, g = C.repo()
    put(folder, ".gitignore", "".join(x + "\n" for x in ignore))
    for s in signs:
        put(folder, s, "\n")
    g("add", "-A", "--", ".gitignore", *signs)
    g("commit", "-q", "-m", "project")
    return e, folder, g


def archived(e, name):
    """{имя: права} архива копии; архива нет — {}."""
    p = e.st("wt-archive", "untracked", name + ".tar.gz")
    if not os.path.isfile(p):
        return {}
    with tarfile.open(p) as tf:
        return {m.name: stat.S_IMODE(m.mode) for m in tf.getmembers()}


def test_env_of_skipped_dirs_1654():
    """.env* из пропускаемых папок — в архиве до удаления копии, с правами исходного файла; прочее из этих папок и всё
    из node_modules и .venv — нет."""
    e, folder, g = project((".vercel", ".next/", ".cache/", "node_modules/", ".venv/", "dist/"), ("package.json",))
    if not env_writable(e.tmp):
        return
    wt = C.copy(folder, g, "w-envs")
    want = (".vercel/.env.development.local", ".next/standalone/.env.production", ".cache/.env.d/token", "dist/.env.local")
    for rel in want:
        put(wt, rel, "FAKE=1\n", 0o600)
    for rel in (".vercel/project.json", ".next/a.js", "dist/a.js", "node_modules/p/.env", ".venv/.env.local",
                ".next/node_modules/p/.env"):
        put(wt, rel)
    check(g("status", "--porcelain", cwd=wt).stdout.strip() == "", "1654: копия не чистая — проба не о том")
    C.age(wt, H4)
    e.run("watch", t=T0)
    got = archived(e, "w-envs")
    check(not os.path.exists(wt), f"1654: копия не убрана: {e.alerts()[-300:]}")
    check(sorted(got) == sorted(want), f"1654: в архиве не то: {sorted(got)}")
    check(all(m == 0o600 for m in got.values()), f"1654: права в архиве шире исходных: {got}")
    tar = e.st("wt-archive", "untracked", "w-envs.tar.gz")
    check(os.path.isfile(tar) and stat.S_IMODE(os.stat(tar).st_mode) == 0o600, "1654: архив читают другие")


def test_env_listed_by_file_1654():
    """Игнорируется только .env*, а не папка: git выдаёт .next/.env.local файлом — тоже в архиве."""
    e, folder, g = project((".env*",))
    if not env_writable(e.tmp):
        return
    wt = C.copy(folder, g, "w-file")
    for rel in (".next/.env.local", "build/.env", "node_modules/p/.env"):
        put(wt, rel, "FAKE=1\n")
    with C.in_process(e) as watch:
        got = sorted(n for _, n in watch._untracked(wt, watch.wt_env(os.path.realpath(folder), wt)))
    check(got == [".next/.env.local", "build/.env"], f"1654: список по файлам: {got}")


def test_build_names_need_sign_1654():
    """out, build, dist, target без файла сборщика рядом — работа, в архив; с ним — сборка, пропускаются. Признак —
    обычный файл в той же папке: ссылка или файл уровнем выше не в счёт; файл (не папка) с таким именем — в архив."""
    names = ("out", "build", "dist", "target")
    e, folder, g = project(names)
    wt = C.copy(folder, g, "w-names")
    signs = {"out": "package.json", "build": "CMakeLists.txt", "dist": "pyproject.toml", "target": "Cargo.toml"}
    for n in names:
        put(wt, f"{n}/work.txt")
        put(wt, f"app-{n}/{n}/made.txt")
        put(wt, f"app-{n}/{signs[n]}")
        put(wt, f"app-{n}/sub/{n}/up.txt")
        put(wt, f"link-{n}/{n}/linked.txt")
        os.symlink(os.path.join(wt, f"app-{n}", signs[n]), os.path.join(wt, f"link-{n}", signs[n]))
        put(wt, f"plain-{n}/{n}")
    with C.in_process(e) as watch:
        got = {n for _, n in watch._untracked(wt, watch.wt_env(os.path.realpath(folder), wt))}
    for n in names:
        check(f"{n}/work.txt" in got, f"1654: {n}/ без признака сборки не в архиве")
        check(f"app-{n}/{n}/made.txt" not in got, f"1654: {n}/ рядом с {signs[n]} в архиве")
        check(f"app-{n}/sub/{n}/up.txt" in got, f"1654: признак уровнем выше принят за сборку {n}/")
        check(f"link-{n}/{n}/linked.txt" in got, f"1654: ссылка принята за признак сборки {n}/")
        check(f"plain-{n}/{n}" in got, f"1654: файл с именем {n} не в архиве")


def test_unreadable_dir_keeps_copy_1654():
    """Папка внутри пропускаемой не прочиталась — что в ней, неизвестно: списка нет, копия остаётся."""
    e, folder, g = project((".vercel",))
    wt = C.copy(folder, g, "w-closed")
    put(wt, ".vercel/in/x")
    closed = os.path.join(wt, ".vercel", "in")
    os.chmod(closed, 0)
    try:
        with C.in_process(e) as watch:
            ok, why = watch.wt_save(wt, watch.wt_env(os.path.realpath(folder), wt), clean=True)
        check(not ok and "не прочитан" in why, f"1654: закрытая папка не остановила архив: {ok} {why}")
    finally:
        os.chmod(closed, 0o700)


def test_ordinary_build_fits_limits_1654():
    """Обычный проект со сборкой больше SAVE_MAX_FILES файлов: копия убирается, в архиве — только своё."""
    e, folder, g = project(("dist/", ".next/", "node_modules/", "notes/"), ("package.json",))
    wt = C.copy(folder, g, "w-built")
    for d in ("dist", ".next/cache", "node_modules/p"):
        os.makedirs(os.path.join(wt, d))
        for i in range(2100):
            open(os.path.join(wt, d, f"{i}.js"), "w").close()
    put(wt, "notes/plan.txt")
    C.age(wt, H4)
    e.run("watch", t=T0)
    check(not os.path.exists(wt), f"1654: копия со сборкой упёрлась в предел: {e.alerts()[-300:]}")
    check(sorted(archived(e, "w-built")) == ["notes/plan.txt"], f"1654: в архиве: {sorted(archived(e, 'w-built'))[:5]}")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in tests:
        try:
            fn()
        except Exception as ex:  # noqa: BLE001
            W.FAILS.append(f"{fn.__name__}: {type(ex).__name__}: {ex}")
            print("ОШИБКА:", fn.__name__, type(ex).__name__, ex)
    print(f"тестов: {len(tests)}, не прошло: {len(W.FAILS)}")
    sys.exit(1 if W.FAILS else 0)
