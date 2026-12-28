#!/usr/bin/env python3
"""Архив уборки копий STATE/wt-archive: что в него попадает, сколько хранится, предел места и что бывает, когда git
молчит (metis-1654, metis-1649, metis-1583).

Запуск: python3.14 -I plugins/pantheon/tests/test_wt_archive.py  (код выхода 0 — все прошли)
Обвязка (репозиторий, копия, возраст) — из test_wt_cleanup.py: всё во временных папках. Значения .env* — подставные.
"""
import contextlib
import errno
import json
import os
import stat
import subprocess
import sys
import tarfile
import time
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_wt_cleanup as C  # noqa: E402  — repo, copy, age, in_process; Env и check — из test_watch

sys.path.insert(0, os.path.join(C.W.ROOT, "lib"))
import notify  # noqa: E402

W, T0, check = C.W, C.T0, C.check
GB = 1024 ** 3
H4, DAY = 4 * 3600, 86400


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
        rows = [n for _, n in watch._untracked(wt, watch.wt_env(os.path.realpath(folder), wt))]
    got = set(rows)
    # app-out/sub/ git выдаёт и целиком, и как app-out/sub/out/
    check(len(rows) == len(got), f"1654: файлы в списке повторяются: {sorted(rows)}")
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


def aged(e, rel, days, now):
    """Файл архива с mtime days назад от now."""
    put(e.st("wt-archive"), rel)
    os.utime(os.path.join(e.st("wt-archive"), rel), (now - days * DAY, now - days * DAY))


def steady(e, now):
    """Часы идут ровно давно: прошлый проход — 5 минут назад."""
    with open(e.st("wt-archive-clock.json"), "w") as fh:
        json.dump({"last": now - 300, "since": now - 30 * DAY}, fh)


def test_archive_expires_1649():
    """Архив старше 90 дней удаляется обычным проходом, свежий цел; срок назван в README. ctime не подделать, поэтому
    «сейчас» прохода — будущее, а свежесть — mtime."""
    readme = open(os.path.join(os.path.dirname(os.path.dirname(W.ROOT)), "README.md"), encoding="utf-8").read()
    with C.in_process(C.repo()[0]) as watch:
        days = watch.WS.ARCHIVE_DAYS
    check(days >= 30 and f"{days} дней (metis-1649)" in " ".join(readme.split()), f"1649: срок {days} не назван в README")
    e, folder, g = C.repo()
    now = time.time() + 400 * DAY
    old = ("removed-2026-01-01.txt", "patches/w-old.patch", "untracked/w-old.tar.gz")
    new = ("removed-2026-02-02.txt", "patches/w-new.patch", "untracked/w-new.tar.gz")
    for rel in old:
        aged(e, rel, days + 1, now)
    for rel in new:
        aged(e, rel, days - 1, now)
    steady(e, now)
    r = e.run("watch", t=now)
    left = {rel for rel in old + new if os.path.exists(e.st("wt-archive", *rel.split("/")))}
    check(left == set(new), f"1649: осталось {sorted(left)}: {r.stdout[-300:]} {r.stderr[-300:]}")
    check("архив копий: удалено файлов старше" in r.stdout, f"1649: удаление не названо: {r.stdout[-300:]}")


def test_clock_jump_keeps_archive_1649():
    """Часы прыгнули вперёд на 400 дней — архив цел, и на следующих проходах тоже; ровный ход 3 дня — старое удаляется.
    Нет записи о прошлом проходе, она битая, из будущего или после простоя — цел. Запись не вышла — цел, тревога."""
    e, _folder, _g = C.repo()
    base, now, said = e.st("wt-archive"), time.time() + 400 * DAY, []
    old = os.path.join(base, "patches", "w-old.patch")
    aged(e, "patches/w-old.patch", 200, now)

    def write_json(p, data):
        with open(p, "w") as fh:
            json.dump(data, fh)

    def broken(p, data):
        raise PermissionError(13, "нет прав")

    with C.in_process(e) as watch:
        P, WS = watch.P, watch.WS
        P.write_json, P.clear_once = write_json, lambda key: None
        P.alert_once = lambda key, value, text, who="": said.append(text)
        clock = e.st("wt-archive-clock.json")
        steady(e, now - 400 * DAY)
        for shift in (0, 300, 2 * DAY):
            WS.expire_told(base, now + shift, P)
            check(os.path.exists(old), f"1649: часы прыгнули вперёд, через {shift} с архив стёрт")
        for bad in (None, [], {"last": "x", "since": 1}, {"last": now + DAY, "since": now - 30 * DAY},
                    {"last": now - 4 * DAY, "since": now - 30 * DAY}, {"last": now - 300, "since": now}):
            if bad is None:
                os.remove(clock)
            else:
                write_json(clock, bad)
            WS.expire_told(base, now, P)
            check(os.path.exists(old), f"1649: запись о проходе {bad} — архив стёрт")
        steady(e, now)
        P.write_json = broken
        WS.expire_told(base, now, P)
        check(os.path.exists(old) and any("wt-archive-clock.json" in x for x in said), f"1649: запись не вышла: {said}")
        P.write_json = write_json
        os.remove(clock)
        for day in range(4):
            check(os.path.exists(old), f"1649: удалено раньше трёх дней ровного хода: день {day}")
            WS.expire_told(base, now + day * DAY, P)
        check(not os.path.exists(old), "1649: часы идут ровно три дня, а старое не удалено")


def test_archive_doubt_keeps_1649():
    """Сомнение — оставить: свежий ctime при старом mtime, время из будущего и нулевое, чужое имя, папка, ссылка-файл и
    ссылка-папка (цель цела). Нечитаемая папка — цела и названа."""
    e, folder, g = C.repo()
    base, now = e.st("wt-archive"), time.time() + 400 * DAY
    outside = os.path.join(e.tmp, "outside")
    put(outside, "victim.tar.gz")
    os.utime(os.path.join(outside, "victim.tar.gz"), (now - 200 * DAY,) * 2)
    with C.in_process(e) as watch:
        expire = watch.WS.expire
        check(expire(base, now) == (0, []), "1649: архива нет — это не сбой")
        aged(e, "patches/w-ctime.patch", 200, time.time())
        check(expire(base, time.time()) == (0, []), "1649: свежий ctime не удержал файл")
        aged(e, "patches/w-future.patch", -1, now)
        put(base, "patches/w-zero.patch")
        os.utime(os.path.join(base, "patches", "w-zero.patch"), (0, 0))
        aged(e, "patches/notes.txt", 200, now)
        aged(e, "other/w.patch", 200, now)
        aged(e, "w-root.patch", 200, now)
        os.makedirs(os.path.join(base, "patches", "dir.patch"))
        os.symlink(os.path.join(outside, "victim.tar.gz"), os.path.join(base, "patches", "link.patch"))
        os.symlink(outside, os.path.join(base, "untracked"))
        before = sorted(os.listdir(os.path.join(base, "patches")))
        gone, bad = expire(base, now)
        after = sorted(os.listdir(os.path.join(base, "patches")))
        check(gone == 1 and set(before) - set(after) == {"w-ctime.patch"}, f"1649: удалено не то: {set(before) - set(after)}")
        check(os.path.isfile(os.path.join(outside, "victim.tar.gz")), "1649: удаление ушло по ссылке")
        check(os.path.isfile(os.path.join(base, "other", "w.patch")) and os.path.isfile(os.path.join(base, "w-root.patch")),
              "1649: удалён файл вне своих мест")
        check(len(bad) == 1 and bad[0].startswith("untracked"), f"1649: ссылка вместо папки не названа: {bad}")
        os.remove(os.path.join(base, "untracked"))
        aged(e, "patches/w-locked.patch", 200, now)
        os.chmod(os.path.join(base, "patches"), 0o500)
        try:
            gone, bad = expire(base, now)
        finally:
            os.chmod(os.path.join(base, "patches"), 0o700)
        check(gone == 0 and bad and "w-locked.patch" in bad[0], f"1649: сбой удаления не назван: {gone} {bad}")


def big(e, rel, days, now, gb):
    """Файл архива в gb ГБ (разреженный: места на диске не берёт) возрастом days дней."""
    aged(e, rel, days, now)
    p = os.path.join(e.st("wt-archive"), rel)
    os.truncate(p, int(gb * GB))
    os.utime(p, (now - days * DAY, now - days * DAY))
    return p


def told(e, now, ok=True):
    """expire_told прохода now → [(ключ, строка тревоги)]; ok — часы идут ровно."""
    said = []
    if ok:
        steady(e, now)
    with C.in_process(e) as watch:
        P = watch.P
        P.clear_once, P.write_json = lambda key: None, lambda p, data: None
        P.alert_once = lambda key, value, text, who="": said.append((key, text))
        watch.WS.expire_told(e.st("wt-archive"), now, P)
    return said


def test_cap_removes_oldest_1583():
    """Сверх 10 ГБ уходят самые старые до предела, из обеих папок; журнал дня и чужое имя целы. Убранное — строкой в
    журнал. Часам верить нельзя — ничего не удаляется, а выход за предел назван."""
    e, _, _ = C.repo()
    now = time.time() + 400 * DAY
    a, b = big(e, "untracked/a.tar.gz", 5, now, 4), big(e, "patches/b.patch", 4, now, 4)
    c, d = big(e, "untracked/c.tar.gz", 3, now, 4), big(e, "untracked/d.tar.gz", 2, now, 4)
    keep = [big(e, "removed-2026-01-01.txt", 80, now, 9), big(e, "patches/notes.txt", 80, now, 9)]
    said = told(e, now, ok=False)
    check(all(map(os.path.exists, (a, b, c, d, *keep))), "1583: часы неясны, а архив удалён")
    check([k for k, _ in said] == ["watch-wt-archive-over"] and "16384 МБ при пределе 10240 МБ" in said[0][1],
          f"1583: часы неясны — выход за предел не назван: {said}")
    said = told(e, now)
    check(not os.path.exists(a) and not os.path.exists(b), "1583: старое сверх предела цело")
    check(all(map(os.path.exists, (c, d, *keep))), "1583: удалено лишнее")
    check(len(said) == 1 and "сверх предела 10240 МБ убрано — 2 (8192 МБ)" in said[0][1], f"1583: нет строки: {said}")
    check(said and notify.alert_route(said[0][1])[0] == "journal", f"1583: строка не в журнал: {said}")
    check(told(e, now) == [], "1583: архив в пределе, а строка есть")


def test_cap_keeps_doubt_1583():
    """Моложе суток, нулевое время, время из будущего и ссылка — целы и сверх предела; строка — Зевсу."""
    e, _, _ = C.repo()
    now = time.time() + 400 * DAY
    files = [big(e, "untracked/fresh.tar.gz", 0.5, now, 6), big(e, "untracked/future.tar.gz", -2, now, 6),
             big(e, "patches/zero.patch", 5, now, 6)]
    os.utime(files[2], (0, 0))
    victim = big(e, "../victim", 50, now, 6)
    os.symlink(victim, os.path.join(e.st("wt-archive"), "patches", "link.patch"))
    said = told(e, now)
    check(all(map(os.path.lexists, (*files, victim))), "1583: удалён файл с неясным возрастом или моложе суток")
    check([k for k, _ in said] == ["watch-wt-archive-over"] and "18432 МБ" in said[0][1], f"1583: нет строки: {said}")
    check("(моложе суток, возраст неясен или не удаляется)" in said[0][1], f"1682: прежний текст изменён: {said}")
    check(said and notify.alert_route(said[0][1])[0] == "zeus", f"1583: превышение не Зевсу: {said}")


def test_cap_undeletable_1583():
    """Файл не удаляется — остаётся в счёте: названы и сбой, и выход за предел, а удаление не названо."""
    e, _, _ = C.repo()
    now = time.time() + 400 * DAY
    p = big(e, "untracked/a.tar.gz", 5, now, 11)
    os.chmod(os.path.dirname(p), 0o500)
    try:
        said = told(e, now)
    finally:
        os.chmod(os.path.dirname(p), 0o700)
    check([k for k, _ in said] == ["watch-wt-archive-over", "watch-wt-archive"] and "a.tar.gz" in said[1][1]
          and os.path.exists(p), f"1583: сбой удаления не назван: {said}")


def test_cap_stuck_told_1682():
    """Неудаляемое старше суток само больше предела — тревога говорит, что остальные копии оставлены намеренно, и они
    целы. Неудаляемое в пределе, а лишнее держат молодые — текст прежний."""
    for gb, kept in ((11, True), (6, False)):
        e, _, _ = C.repo()
        now = time.time() + 400 * DAY
        stuck = big(e, "untracked/a.tar.gz", 5, now, gb)
        other = big(e, "patches/b.patch", 4 if kept else 0.5, now, 1 if kept else 6)
        os.chmod(os.path.dirname(stuck), 0o500)
        try:
            said = told(e, now)
        finally:
            os.chmod(os.path.dirname(stuck), 0o700)
        over = [text for k, text in said if k == "watch-wt-archive-over"]
        check(len(over) == 1 and ("остальные копии оставлены намеренно" in over[0]) == kept, f"1682: {gb} ГБ: {said}")
        check(kept or "(моложе суток, возраст неясен или не удаляется)" in "".join(over), f"1682: прежний текст: {said}")
        check(os.path.exists(stuck) and os.path.exists(other), f"1682: {gb} ГБ: копия удалена")


def test_cap_pair_together_1591():
    """Сверх предела патч и tar.gz одной копии уходят вместе; половина моложе суток держит обе."""
    e, _, _ = C.repo()
    now = time.time() + 400 * DAY
    young = [big(e, "patches/y.patch", 9, now, 1), big(e, "untracked/y.tar.gz", 0.5, now, 1)]
    pair = [big(e, "patches/a.patch", 5, now, 1), big(e, "untracked/a.tar.gz", 3, now, 6)]
    other = big(e, "untracked/b.tar.gz", 4, now, 6)
    told(e, now)
    check(all(map(os.path.exists, pair + young)) and not os.path.exists(other), "1591: возраст пары не по новейшему")
    big(e, "untracked/c.tar.gz", 2, now, 3)
    said = told(e, now)
    check(not any(map(os.path.exists, pair)), "1591: от пары осталась половина")
    check(all(map(os.path.exists, young)), "1591: половина пары моложе суток, а удалено")
    check("убрано — 2 (7168 МБ)" in said[0][1], f"1591: счёт пары: {said}")


def test_expire_pair_together_1591():
    """Срок: пара уходит, когда стары обе половины; чужие имена и чужие расширения в папках архива целы; половину не
    удалить или папку не прочитать — целы обе."""
    e, _, _ = C.repo()
    now = time.time() + 400 * DAY
    with C.in_process(e) as watch:
        expire, shrink = watch.WS.expire, watch.WS.shrink
        foreign = [big(e, rel, 200, now, 0) for rel in ("patches/x.tar.gz", "patches/n.txt", "untracked/x.patch",
                                                        "untracked/n.zip")]
        half = [big(e, "patches/h.patch", 200, now, 0), big(e, "untracked/h.tar.gz", 1, now, 0)]
        check(expire(base := e.st("wt-archive"), now) == (0, []) and all(map(os.path.exists, half)),
              "1591: удалена старая половина пары")
        check(shrink(base, now, cap=0)[0] == 0 and all(map(os.path.exists, foreign + half)), "1591: предел тронул чужое или половину")
        pair = [big(e, "patches/p.patch", 200, now, 0), big(e, "untracked/p.tar.gz", 200, now, 0)]
        for sub, mode in (("untracked", 0o500), ("patches", 0o500), ("untracked", 0o000)):
            os.chmod(os.path.join(base, sub), mode)
            try:
                gone, bad = expire(base, now)
            finally:
                os.chmod(os.path.join(base, sub), 0o700)
            check(gone == 0 and bad and all(map(os.path.exists, pair)), f"1591: {sub} {mode:o}: {gone} {bad}")
        check(expire(base, now) == (2, []) and not any(map(os.path.exists, pair)), "1591: старая пара цела")
        check(all(map(os.path.exists, foreign)), "1591: чужой файл удалён сроком")
        pair = [big(e, "patches/q.patch", 200, now, 0), big(e, "untracked/q.tar.gz", 200, now, 0)]
        real, calls = os.listdir, []

        def listdir(path):
            calls.append(path)
            if len(calls) == 3:   # третья папка — untracked
                raise OSError(5, "сбой чтения")
            return real(path)

        os.listdir = listdir
        try:
            gone, bad = expire(base, now)
        finally:
            os.listdir = real
        check(gone == 0 and bad == ["untracked: сбой чтения"] and all(map(os.path.exists, pair)),
              f"1591: список не прочитан, а половина удалена: {gone} {bad}")


def old_pair(e, stem):
    now = time.time() + 400 * DAY
    return now, [big(e, f"patches/{stem}.patch", 200, now, 0), big(e, f"untracked/{stem}.tar.gz", 200, now, 0)]


def test_open_error_keeps_pair_1679():
    """Любой сбой открытия untracked оставляет пару; файл или ссылка вместо папки — не наша, патч уходит по сроку."""
    e, _, _ = C.repo()
    now, pair = old_pair(e, "p")
    base = e.st("wt-archive")
    with C.in_process(e) as watch:
        for code in (errno.EIO, errno.EMFILE, errno.EACCES):
            real = os.open

            def fail(path, *args, code=code, real=real, **kw):
                if path == "untracked":
                    raise OSError(code, "сбой открытия")
                return real(path, *args, **kw)

            os.open = fail
            try:
                got = watch.WS.expire(base, now), watch.WS.shrink(base, now, cap=0)[0]
            finally:
                os.open = real
            check(got == ((0, ["untracked: сбой открытия"]), 0) and all(map(os.path.exists, pair)),
                  f"1679: errno {code}: {got}")
        os.remove(pair[1])
        folder = os.path.dirname(pair[1])
        os.rmdir(folder)
        for make in (lambda: put(base, "untracked"), lambda: os.symlink("patches", folder)):
            make()
            put(base, "patches/p.patch")
            gone, _bad = watch.WS.expire(base, time.time() + 400 * DAY)
            check(gone == 1 and not os.path.exists(pair[0]), f"1679: чужое вместо папки держит патч: {gone}")
            os.remove(folder)


def test_flag_keeps_pair_1679():
    """Флаг, не дающий удалить, на любой половине или на её папке — до первого удаления, пара цела (подставной st_flags:
    на Linux chflags нет)."""
    e, _, _ = C.repo()
    now, pair = old_pair(e, "p")
    base = e.st("wt-archive")
    fields = ("st_ino", "st_ctime_ns", "st_size", "st_mode", "st_mtime", "st_ctime")
    with C.in_process(e) as watch:
        for target in (*pair, os.path.dirname(pair[1])):
            for flag in (stat.UF_IMMUTABLE, stat.UF_APPEND, stat.SF_IMMUTABLE, stat.SF_APPEND):
                real, realf, ino = os.stat, os.fstat, os.stat(target).st_ino

                def flagged(st, ino=ino, flag=flag):
                    return types.SimpleNamespace(**{k: getattr(st, k) for k in fields},
                                                 st_flags=flag if st.st_ino == ino else 0)

                os.stat = lambda *a, real=real, flagged=flagged, **kw: flagged(real(*a, **kw))
                os.fstat = lambda fd, realf=realf, flagged=flagged: flagged(realf(fd))
                try:
                    gone, bad = watch.WS.expire(base, now)
                finally:
                    os.stat, os.fstat = real, realf
                check(gone == 0 and len(bad) == 1 and all(map(os.path.exists, pair)),
                      f"1679: флаг {flag} на {os.path.basename(target)}: {gone} {bad}")
        if not hasattr(os, "chflags"):
            print("пропущено: нужен macOS — настоящий chflags uchg")
            return
        for target in pair:
            os.chflags(target, stat.UF_IMMUTABLE)
            try:
                gone, bad = watch.WS.expire(base, now)
            finally:
                os.chflags(target, 0)
            check(gone == 0 and bad and all(map(os.path.exists, pair)), f"1679: uchg: {gone} {bad}")


def test_cap_skips_flagged_1680():
    """Самая старая пара с флагом uchg остаётся в счёте: уходят следующие по старшинству до предела, более новые целы
    (подставной st_flags: на Linux chflags нет)."""
    e, _, _ = C.repo()
    now = time.time() + 400 * DAY
    pair = [big(e, "patches/a.patch", 9, now, 100 / GB), big(e, "untracked/a.tar.gz", 9, now, 200 / GB)]
    b, c, d = [big(e, f"untracked/{n}.tar.gz", days, now, 100 / GB) for n, days in (("b", 5), ("c", 4), ("d", 3))]
    fields = ("st_ino", "st_ctime_ns", "st_size", "st_mode", "st_mtime", "st_ctime")
    ino = os.stat(pair[0]).st_ino
    with C.in_process(e) as watch:
        real = os.stat

        def flagged(*a, **kw):
            st = real(*a, **kw)
            return types.SimpleNamespace(**{k: getattr(st, k) for k in fields},
                                         st_flags=stat.UF_IMMUTABLE if st.st_ino == ino else 0)

        os.stat = flagged
        try:
            got = watch.WS.shrink(e.st("wt-archive"), now, cap=500)
        finally:
            os.stat = real
    check(got[:3] == (1, 100, 500) and len(got[3]) == 1 and "a.patch" in got[3][0], f"1680: счёт: {got}")
    check(all(map(os.path.exists, (*pair, c, d))) and not os.path.exists(b), "1680: удалено не то")


def test_cap_stuck_flag_1680():
    """Пара с флагом сама больше предела — предел недостижим: не удалено ничего, причина названа."""
    e, _, _ = C.repo()
    now = time.time() + 400 * DAY
    pair = [big(e, "patches/a.patch", 9, now, 300 / GB), big(e, "untracked/a.tar.gz", 9, now, 300 / GB)]
    rest = [big(e, f"untracked/{n}.tar.gz", days, now, 100 / GB) for n, days in (("b", 5), ("c", 4), ("d", 3))]
    fields = ("st_ino", "st_ctime_ns", "st_size", "st_mode", "st_mtime", "st_ctime")
    ino = os.stat(pair[0]).st_ino
    with C.in_process(e) as watch:
        real = os.stat

        def flagged(*a, **kw):
            st = real(*a, **kw)
            return types.SimpleNamespace(**{k: getattr(st, k) for k in fields},
                                         st_flags=stat.UF_IMMUTABLE if st.st_ino == ino else 0)

        os.stat = flagged
        try:
            got = watch.WS.shrink(e.st("wt-archive"), now, cap=500)
        finally:
            os.stat = real
    check(got[:3] == (0, 0, 900) and len(got[3]) == 1 and "a.patch" in got[3][0], f"1680: флаг сверх предела: {got}")
    check(all(map(os.path.exists, pair + rest)), "1680: предел недостижим, а копии стёрты")


def test_cap_stuck_folder_1680():
    """untracked заперта и сама больше предела — патчи целы. Моложе суток в этот счёт не входит: патчи уходят."""
    e, _, _ = C.repo()
    now = time.time() + 400 * DAY
    locked = big(e, "untracked/a.tar.gz", 9, now, 600 / GB)
    patches = [big(e, f"patches/{n}.patch", days, now, 100 / GB) for n, days in (("b", 5), ("c", 4))]
    folder = os.path.dirname(locked)
    with C.in_process(e) as watch:
        os.chmod(folder, 0o500)
        try:
            got = watch.WS.shrink(e.st("wt-archive"), now, cap=500)
            check(got[:3] == (0, 0, 800) and len(got[3]) == 1 and "a.tar.gz" in got[3][0], f"1680: папка: {got}")
            check(all(map(os.path.exists, patches)), "1680: папка заперта сверх предела, а патчи стёрты")
            os.utime(locked, (now - 0.5 * DAY, now - 0.5 * DAY))
            got = watch.WS.shrink(e.st("wt-archive"), now, cap=500)
        finally:
            os.chmod(folder, 0o700)
    check(got == (2, 200, 600, []) and os.path.exists(locked), f"1680: молодая вошла в неудаляемое: {got}")


@contextlib.contextmanager
def passing(e, reqs):
    """Проход worktrees() в процессе: lock взят, тревоги — в список, заявки — reqs (кэши окон не читаются)."""
    @contextlib.contextmanager
    def lock(name, block=True):
        yield True

    said, dropped = [], []
    with C.in_process(e) as watch:
        P, saved = watch.P, (watch._git, watch.wt_requests, watch._drop)
        P.lock, P.wt_roots = lock, lambda fs: [os.path.realpath(f) for f in fs]
        P.alert_once = lambda key, value, text, who="": said.append(text)
        P.clear_once, P.write_json = lambda key: None, lambda p, data: None
        watch.wt_requests, watch._drop = lambda doms, t: dict(reqs), lambda items: dropped.extend(items or ())
        try:
            yield watch, said, dropped
        finally:
            watch._git, watch.wt_requests, watch._drop = saved


def test_git_timeout_one_copy_1649():
    """git не ответил на одной копии (status): она цела и названа в тревоге, вторая в том же проходе убрана. Не ответил
    `branch -d` после удаления — копия всё равно в журнале."""
    e, folder, g = C.repo()
    slow, good = C.copy(folder, g, "a-slow"), C.copy(folder, g, "b-good")
    for wt in (slow, good):
        C.age(wt, H4)
    with passing(e, {}) as (watch, said, _):
        real = watch._git

        def git(*args, **kw):
            if ("status" in args and slow in args) or "-d" in args:
                raise subprocess.TimeoutExpired(["git", *args], 30)
            return real(*args, **kw)

        watch._git = git
        watch.worktrees([], [], {"g-dir": [folder]}, T0)
    check(os.path.isdir(slow), "1649: копия с молчащим git убрана")
    check(any("a-slow" in x and "git не ответил за 30 с" in x for x in said), f"1649: тревоги нет: {said}")
    check(not os.path.exists(good), "1649: таймаут одной копии остановил проход")
    check("b-good" in C.journal(e), "1649: таймаут branch -d — убранной копии нет в журнале")


def test_git_timeout_one_repo_1649():
    """git не ответил на список копий одного репозитория или на prune: тревога, его копии и заявки целы, копия другого
    репозитория убрана."""
    e, folder, g = C.repo()
    e2, other, g2 = C.repo()
    slow, good = C.copy(folder, g, "w-slow"), C.copy(other, g2, "w-good")
    for wt in (slow, good):
        C.age(wt, H4)
    root = os.path.realpath(folder)
    with passing(e, {slow: [("d", "n")], good: [("d", "g")]}) as (watch, said, dropped):
        real = watch._git

        def git(*args, **kw):
            if root in args and "list" in args or "--git-common-dir" in args:
                raise subprocess.TimeoutExpired(["git", *args], 30)
            return real(*args, **kw)

        watch._git = git
        watch.worktrees([], [], {"g-dir": [folder, other]}, T0)
    check(os.path.isdir(slow) and not os.path.exists(good), "1649: репозиторий с молчащим git остановил проход")
    check(dropped == [("d", "g")], f"1649: сняты заявки: {dropped}")
    for r in (root, os.path.realpath(other)):
        check(any(r in x and "не ответил в срок" in x for x in said), f"1649: нет тревоги о {r}: {said}")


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
