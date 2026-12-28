#!/usr/bin/env python3
"""Сокеты окнам ролей ([sb-simplify], «да» владельца 27.10).

Запуск: python3 -I plugins/pantheon/tests/test_window_ports.py  (код выхода 0 — все прошли)
- `pantheon domains build` на временном HOME: окна направлений и мастерская получают allowUnixSockets — ровно свой кэш,
  и PANTHEON_TMP — папку tmp в нём;
- allowLocalBinding — только у окна направления из policy.toml [local_ports] (metis-1212): он открывает весь localhost
  (местный прокси — выход наружу мимо allowedDomains, 9222); соседу, мастерской, штабу и Гестии — нет, кривой раздел — нет;
- пароль демона CDP закрыт всем окнам: denyRead песочницы и правило Read(…/**);
- окна задач расписания, Гестии и штаба сокетов не получают.
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(PLUGIN, "lib", "pantheon.py")
RUN_PY = os.path.join(os.path.dirname(LIB), "run.py")  # загрузчик, как bin/pantheon: .pyc (metis-0544)
ROOT = os.path.realpath(tempfile.mkdtemp(prefix="win-ports-"))
atexit.register(shutil.rmtree, ROOT, True)
results = []


def check(name, cond):
    results.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + name)


def py311():
    return sys.executable


def main():
    tmp = os.path.join(ROOT, "h")
    home, state = os.path.join(tmp, "pantheon"), os.path.join(tmp, "state")
    os.makedirs(home)
    for d in ("projects/br", "projects/nk", "ai/knowledge", "ai/workshop"):
        os.makedirs(os.path.join(tmp, d), exist_ok=True)
    with open(os.path.join(home, "directions.toml"), "w") as fh:
        fh.write('[[direction]]\nname = "athena-shop"\nfolders = ["~/projects/br"]\n'
                 '[[direction]]\nname = "nike-shop"\nfolders = ["~/projects/nk"]\n')
    out = os.path.join(state, "settings")
    win = lambda n: json.load(open(os.path.join(out, n + ".json")))  # noqa: E731

    def build(*args):
        env = {"PATH": os.environ["PATH"], "HOME": tmp, "PANTHEON_HOME": home, "PANTHEON_STATE": state,
               "PANTHEON_NO_NOTIFY": "1"}
        r = subprocess.run([py311(), "-I", RUN_PY, "domains", "build", *args], env=env, capture_output=True, text=True,
                           timeout=120)
        if r.returncode:
            print(r.stderr)
        return r.returncode == 0

    check("сборка прошла", build())
    for n in ("athena-shop", "workshop"):
        net = win(n)["sandbox"]["network"]
        cache = os.path.realpath(os.path.join(tmp, "Library", "Caches", "pantheon-sandbox", n))
        check(f"{n}: allowUnixSockets — ровно свой кэш", net.get("allowUnixSockets") == [cache])
        check(f"{n}: PANTHEON_TMP — tmp в своём кэше", win(n)["env"].get("PANTHEON_TMP") == os.path.join(cache, "tmp"))
        # allowLocalBinding открывает весь localhost: местный прокси (выход наружу мимо allowedDomains) и 9222 браузера
        check(f"{n}: allowLocalBinding нет", "allowLocalBinding" not in net)
    for n in ("athena-shop", "hq", "hestia", "job-clio"):
        if os.path.isfile(os.path.join(out, n + ".json")):
            check(f"{n}: пароль демона CDP в denyRead", any(x.endswith("/.config/cdp-daemon")
                                                           for x in win(n)["sandbox"]["filesystem"]["denyRead"]))
            check(f"{n}: пароль демона CDP закрыт правилом Read",
                  "Read(~/.config/cdp-daemon/**)" in win(n)["permissions"]["deny"])
    # ключи outside (metis-1016, argus #410 Б2): dev-ключи серверов и ключи тестов (строка боевой базы) — всем окнам
    # закрыты, как пароль CDP: каждая собранная роль, и denyRead песочницы, и правило Read
    names = sorted(f[:-5] for f in os.listdir(out) if f.endswith(".json"))
    check(f"собраны окна направления, мастерской, Гестии и штаба ({len(names)})",
          {"athena-shop", "workshop", "hestia", "hq"} <= set(names))
    for sub in ("env", "test-env"):
        key_dir = os.path.join(state, "outside", sub)
        rule = f"Read(~/state/outside/{sub}/**)"
        bad_sb = [n for n in names if key_dir not in win(n)["sandbox"]["filesystem"]["denyRead"]]
        bad_rd = [n for n in names if rule not in win(n).get("permissions", {}).get("deny", [])]
        check(f"STATE/outside/{sub}: в denyRead песочницы всех окон (нет у {bad_sb})", not bad_sb)
        check(f"STATE/outside/{sub}: правило {rule} у всех окон (нет у {bad_rd})", not bad_rd)
    # список скриптов с ключом (metis-1287): правит владелец, окно узнаёт только причину отказа
    allow, rule = os.path.join(state, "outside", "run-allow.toml"), "Read(~/state/outside/run-allow.toml)"
    bad_sb = [n for n in names if allow not in win(n)["sandbox"]["filesystem"]["denyRead"]]
    bad_rd = [n for n in names if rule not in win(n).get("permissions", {}).get("deny", [])]
    check(f"run-allow.toml: в denyRead песочницы всех окон (нет у {bad_sb})", not bad_sb)
    check(f"run-allow.toml: правило {rule} у всех окон (нет у {bad_rd})", not bad_rd)
    # ключи демона Claude Code (metis-1026, К2): control.key и roster.json — ввод в PTY любой сессии от имени владельца
    daemon = os.path.join(tmp, ".claude", "daemon")
    bad_sb = [n for n in names if daemon not in win(n)["sandbox"]["filesystem"]["denyRead"]]
    bad_rd = [n for n in names if "Read(~/.claude/daemon/**)" not in win(n).get("permissions", {}).get("deny", [])]
    check(f"~/.claude/daemon: в denyRead песочницы всех окон (нет у {bad_sb})", not bad_sb)
    check(f"~/.claude/daemon: правило Read(~/.claude/daemon/**) у всех окон (нет у {bad_rd})", not bad_rd)
    for n in ("hq", "hestia", "job-clio"):
        if os.path.isfile(os.path.join(out, n + ".json")):
            net = win(n)["sandbox"]["network"]
            check(f"{n}: без сокетов", "allowUnixSockets" not in net)
    # [local_ports] policy.toml (metis-1212): порты — ровно названному направлению, остальная сеть прежняя
    before = win("athena-shop")["sandbox"]["network"]
    os.makedirs(os.path.join(tmp, ".claude", "pantheon"), exist_ok=True)

    def ports(text):
        """Сборка с этим policy.toml → (окна с портами, окна с PANTHEON_PORTS, есть ли тревога)."""
        with open(os.path.join(tmp, ".claude", "pantheon", "policy.toml"), "w") as fh:
            fh.write(text)
        done = build()
        got = [n for n in names if "allowLocalBinding" in win(n)["sandbox"]["network"]]
        told = any(f.startswith("local-ports-bad") for f in os.listdir(os.path.join(state, "once")))
        return done, got, [n for n in names if "PANTHEON_PORTS" in win(n).get("env", {})], told

    got = ports('[local_ports]\nwindows = ["athena-shop"]\n')
    check(f"порты — только athena-shop, тревоги нет {got}", got == (True, ["athena-shop"], ["athena-shop"], False))
    check("остальная сеть окна не изменилась",
          win("athena-shop")["sandbox"]["network"] == {**before, "allowLocalBinding": True})
    for name, text in (("не список", 'windows = "athena-shop"'), ("не направления", 'windows = ["workshop", "hq", 1, ["athena-shop"]]')):
        got = ports(f"[local_ports]\n{text}\n")
        check(f"{name}: портов нет ни у кого, тревога {got}", got == (True, [], [], True))
    ports("")
    got = ports('[local_ports]\nwindow = ["athena-shop"]\n')
    check(f"опечатка в ключе (window): портов нет, тревога {got}", got == (True, [], [], True))


if __name__ == "__main__":
    main()
    print(f"\n{sum(results)}/{len(results)} прошли")
    sys.exit(0 if results and all(results) else 1)
