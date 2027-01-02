#!/usr/bin/env python3
"""Тесты обёртки чата Orca (metis-1713): bin/pantheon-claude и «одна роль — один хозяин».

Запуск: python3 -I plugins/pantheon/tests/test_chat_shim.py  (код выхода 0 — все прошли)
claude подменён скриптом в PATH: `claude agents --json --all` отдаёт FAKE_AGENTS, остальные вызовы печатают в stdout
свои argv, окружение и папку. HOME, STATE и ~/ai/pantheon — временные.
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _py311 import PY311, mkroot  # noqa: E402 — путь к соседу добавлен строкой выше

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIM = os.path.join(ROOT, "bin", "pantheon-claude")
BASE = os.path.realpath(mkroot("chat-shim-"))
atexit.register(shutil.rmtree, BASE, True)

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
if sys.argv[1:3] == ["agents", "--json"]:
    sys.stdin.read()  # ввод чата обёртка подменяет на /dev/null: прочитанное здесь не пропадает у claude
    print(os.environ.get("FAKE_AGENTS") or "[]")
    sys.exit(0)
if os.environ.get("FAKE_HOLD"):
    time.sleep(60)
keys = ("PANTHEON_ROLE", "PANTHEON_SESSION", "CLAUDE_CODE_ENTRYPOINT")
print(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "env": {k: os.environ.get(k) for k in keys},
                  "stdin": sys.stdin.read()}))
'''
CHAT = ["--output-format", "stream-json", "--verbose", "--input-format", "stream-json", "--permission-prompt-tool",
        "stdio", "--permission-mode", "acceptEdits"]
ORCA = {"fastMode": True, "precomputeCompactionEnabled": False, "disableAllHooks": True,
        "permissions": {"allow": ["Bash(ls:*)"], "deny": ["Read(x)"]}, "sandbox": {"enabled": False}}


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text if isinstance(text, str) else json.dumps(text, ensure_ascii=False))
    if mode:
        os.chmod(path, mode)


class Shim(unittest.TestCase):
    def setUp(self):
        self.root = os.path.join(BASE, self.id().rsplit(".", 1)[-1])
        j = lambda *p: os.path.join(self.root, *p)  # noqa: E731
        self.home, self.state, self.hq = j("home"), j("state"), j("home", "ai", "pantheon")
        self.proj, self.plain = j("home", "projects", "app"), j("home", "projects", "plain")
        self.task = j("home", "ai", "workshop", "probe")
        for d in (self.hq, self.proj, self.plain, self.task):
            os.makedirs(d, exist_ok=True)
        write(j("bin", "claude"), FAKE.replace("#!/usr/bin/env python3", "#!" + PY311), 0o755)
        write(os.path.join(self.hq, "directions.toml"),
              f'[[direction]]\nname = "athena-app"\nfolders = ["{self.proj}"]\n')
        write(os.path.join(self.state, "domains.json"), {"domains": {"athena-app": [self.proj]}})
        for name in ("athena-app", "hq", "workshop"):
            write(os.path.join(self.state, "settings", name + ".json"), {
                "env": {"KEEP": "role"}, "sandbox": {"enabled": True}, "worktree": {"baseRef": "head"},
                "permissions": {"deny": ["Read(secret)"]},
                "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": []}]}})
        self.env = {"HOME": self.home, "PANTHEON_STATE": self.state, "PANTHEON_HOME": self.hq, "PANTHEON_TEST": "1",
                    "PANTHEON_PYTHON": PY311, "PATH": j("bin") + os.pathsep + "/usr/bin:/bin:/usr/sbin:/sbin",
                    "CLAUDE_CODE_ENTRYPOINT": "orca", "TMPDIR": BASE}

    def run_shim(self, cwd, args, env=None, agents=(), shim=SHIM):
        r = subprocess.run([shim, *args], cwd=cwd, env={**self.env, "FAKE_AGENTS": json.dumps(list(agents)),
                           **(env or {})}, input="ввод чата", capture_output=True, text=True, timeout=120)
        got = json.loads(r.stdout) if r.returncode == 0 and r.stdout.startswith("{") else None
        return r, got

    def role_of(self, got):
        argv = got["argv"]
        return (argv[argv.index("--agent") + 1], argv[argv.index("--name") + 1]) if "--agent" in argv else None

    def unchanged(self, cwd, args, env=None):
        r, got = self.run_shim(cwd, args, env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(got["argv"], args)
        self.assertIsNone(got["env"]["PANTHEON_ROLE"])
        self.assertEqual(r.stderr, "")

    def test_plain_folder_and_service_calls_unchanged(self):
        args = [*CHAT, "--settings", json.dumps(ORCA)]
        self.unchanged(self.plain, args)
        self.unchanged(self.proj, args, {"CLAUDE_CODE_ENTRYPOINT": "cli"})
        self.unchanged(self.proj, ["--version"])
        self.unchanged(self.proj, [*CHAT, "--agent", "other"])
        self.unchanged(self.proj, [*CHAT, "--no-session-persistence"])
        self.unchanged(self.proj, ["agents", "list"])
        listing = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                   "--strict-mcp-config", "--settings", '{"disableAllHooks":true}']  # меню «/» чата Orca
        self.unchanged(self.proj, listing)
        self.assertFalse(os.path.exists(os.path.join(self.state, "chat", "athena-app.json")))

    def test_direction_role_and_settings_merge(self):
        r, got = self.run_shim(self.proj, [*CHAT, "--model", "haiku", "--settings", json.dumps(ORCA),
                                           "--session-id", "11111111-aaaa"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.role_of(got), ("domain-coordinator", "athena-app"))
        argv = got["argv"]
        self.assertEqual(argv.count("--settings"), 1)
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "acceptEdits")
        self.assertEqual(argv[:len(CHAT)], CHAT)
        self.assertNotIn("--bg", argv)
        self.assertEqual(got["stdin"], "ввод чата")
        self.assertIn("disableAllHooks", r.stderr)
        with open(argv[argv.index("--settings") + 1], encoding="utf-8") as fh:
            s = json.load(fh)
        self.assertTrue(s["fastMode"])
        self.assertNotIn("disableAllHooks", s)
        self.assertNotIn("worktree", s)
        self.assertEqual(s["sandbox"], {"enabled": True})
        self.assertEqual(s["permissions"]["deny"], ["Read(secret)", "Read(x)"])
        self.assertNotIn("allow", s["permissions"])
        self.assertEqual(len(s["hooks"]["PreToolUse"]), 1)
        self.assertEqual((s["env"]["PANTHEON_ROLE"], s["env"]["PANTHEON_SESSION"], s["env"]["KEEP"]),
                         ("domain-coordinator", "athena-app", "role"))

    def test_orca_does_not_widen_role(self):
        orca = {"permissions": {"allow": ["Bash(gh *)"], "deny": ["Read(y)"]}, "autoMode": {"environment": ["x"]}}
        r, got = self.run_shim(self.proj, [*CHAT, "--settings", json.dumps(orca), "--", "запрос"])
        self.assertEqual(r.returncode, 0, r.stderr)
        argv = got["argv"]
        self.assertEqual(argv[-2:], ["--", "запрос"])
        self.assertLess(argv.index("--agent"), argv.index("--"))
        with open(argv[argv.index("--settings") + 1], encoding="utf-8") as fh:
            s = json.load(fh)
        self.assertNotIn("Bash(gh *)", s["permissions"].get("allow") or [])
        self.assertIn("Read(y)", s["permissions"]["deny"])
        self.assertNotIn("autoMode", s)

    def test_appended_prompts_go_into_one_file(self):
        write(os.path.join(self.proj, "AGENTS.md"), "правила проекта")
        r, got = self.run_shim(self.proj, [*CHAT, "--append-system-prompt", "бот", "--settings", "{}"])
        self.assertEqual(r.returncode, 0, r.stderr)
        argv = got["argv"]
        self.assertNotIn("--append-system-prompt", argv)
        self.assertEqual(argv.count("--append-system-prompt-file"), 1)
        with open(argv[argv.index("--append-system-prompt-file") + 1], encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("правила проекта", text)
        self.assertTrue(text.endswith("бот"))

    def test_window_rebuild_keeps_orca_settings(self):
        r, _ = self.run_shim(self.proj, [*CHAT, "--settings", json.dumps(ORCA)])
        self.assertEqual(r.returncode, 0, r.stderr)
        out = os.path.join(self.state, "settings")
        code = (f"import sys; sys.path.insert(0, {os.path.join(ROOT, 'lib')!r}); import pantheon as P\n"
                f"P.write_window({out!r}, 'athena-app', {{'sandbox': {{'enabled': True}}, 'worktree': {{}},"
                " 'permissions': {'deny': ['Read(new)']}})")
        p = subprocess.run([PY311, "-I", "-c", code], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(os.path.join(out, "run", "athena-app.chat.json"), encoding="utf-8") as fh:
            s = json.load(fh)
        self.assertTrue(s["fastMode"])
        self.assertNotIn("worktree", s)
        self.assertEqual(s["permissions"]["deny"], ["Read(new)", "Read(x)"])

    def test_hq_and_workshop(self):
        for cwd, want in ((self.hq, ("hq", "zeus")), (self.task, ("workshop", "daedalus-probe"))):
            r, got = self.run_shim(cwd, CHAT)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.role_of(got), want)

    def test_resume_only_of_role_conversation(self):
        sid, own = "aaaaaaaa-0000", "bbbbbbbb-0000"
        enc = "".join(c if c.isascii() and c.isalnum() else "-" for c in self.proj)
        for s, lines in ((sid, [{"type": "user"}]), (own, [{"type": "agent-setting",
                                                            "agentSetting": "domain-coordinator"}])):
            write(os.path.join(self.home, ".claude", "projects", enc, s + ".jsonl"),
                  "".join(json.dumps(x, separators=(",", ":")) + "\n" for x in lines))
        self.unchanged(self.proj, [*CHAT, "--resume", sid])
        self.unchanged(self.proj, [*CHAT, "--resume", sid, "--fork-session"])
        r, got = self.run_shim(self.proj, [*CHAT, "--resume", own])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.role_of(got), ("domain-coordinator", "athena-app"))

    def refused(self, agents=(), args=CHAT):
        r, _ = self.run_shim(self.proj, args, agents=agents)
        self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)
        return r.stderr

    def test_role_busy(self):
        bg = {"id": "ab12", "name": "athena-app", "state": "working", "kind": "background", "sessionId": "s1", "pid": 1}
        self.assertIn("claude attach ab12", self.refused([bg]))
        self.assertIn("claude stop ab12", self.refused([{**bg, "state": "done"}]))
        tab = {"name": "athena-app", "kind": "interactive", "sessionId": "s2", "pid": 1}
        self.assertIn("во вкладке", self.refused([tab]))
        r, _ = self.run_shim(self.proj, CHAT, agents=[{**bg, "state": "stopped", "pid": None}])
        self.assertEqual(r.returncode, 0, r.stderr)
        write(os.path.join(self.state, "stopped", "athena-app"), "")
        self.assertIn("pantheon resume athena-app", self.refused())

    def py(self, code):
        head = f"import sys; sys.path.insert(0, {os.path.join(ROOT, 'lib')!r}); import pantheon as P\n"
        p = subprocess.run([PY311, "-I", "-c", head + code], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def test_open_chat_is_seen_and_stale_record_is_not(self):
        args = [*CHAT, "--session-id", "cccccccc-0000"]
        hold = subprocess.Popen([SHIM, *args], cwd=self.proj, env={**self.env, "FAKE_HOLD": "1"},
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(hold.wait)
        self.addCleanup(hold.kill)
        record = os.path.join(self.state, "chat", "athena-app.json")
        for _ in range(600):
            if os.path.exists(record):
                break
            time.sleep(0.1)
        seen = self.py("live = P.live_copies('athena-app', [])\n"
                       "print(P.copies_message('athena-app', live))\n"
                       "print(P.watch_mod().wake_block('athena-app', [], P.sessions_registry(), False))\n"
                       "P.watch_mod().who()")
        self.assertIn("открыта в чате Orca (pid", seen)
        self.assertIn("уже работает", seen)
        self.assertRegex(seen, r"athena-app +открыта в чате Orca")
        # владелец переименовал чат: claude пишет новое имя в свою запись и в claude agents
        with open(record, encoding="utf-8") as fh:
            pid = json.load(fh)["pid"]
        own = os.path.join(self.home, ".claude", "sessions", f"{pid}.json")
        row = {"pid": pid, "sessionId": "cccccccc-0000", "name": "Новое имя", "kind": "interactive"}
        write(own, row)
        self.assertEqual(self.py(f"print(*(len(P.live_copies('athena-app', a)) for a in ([], [{row!r}])))\n"
                                 f"print(P.watch_mod().wake_block('athena-app', [{row!r}], P.sessions_registry(), False))"
                                 ).split("\n")[:2], ["1 1", "уже работает"])
        os.remove(own)
        self.assertIn("открыта в чате Orca", self.refused(args=[*CHAT, "--session-id", "dddddddd-0000"]))
        r, _ = self.run_shim(self.proj, args)  # тот же разговор: Orca перезапустил свой процесс
        self.assertEqual(r.returncode, 0, r.stderr)
        hold.kill()
        hold.wait()
        self.assertEqual(self.py("print(P.live_copies('athena-app', []))").strip(), "[]")

    def test_zeus_is_not_raised_next_to_chat(self):
        """Передачи Зевсу зовут claude respawn сами: при открытом чате старая фоновая копия не встаёт."""
        fake = os.path.join(self.root, "bin", "claude")
        with open(fake, encoding="utf-8") as fh:
            body = fh.read()
        mark = os.path.join(self.root, "respawned")
        write(fake, body.replace("import json, os, sys, time\n", "import json, os, sys, time\n"
              f"if sys.argv[1:2] == ['respawn']:\n    open({mark!r}, 'a').write('x')\n    sys.exit(0)\n"), 0o755)
        old = [{"id": "ab12cd34", "name": "zeus", "state": "done", "kind": "background", "sessionId": "aaaaaaaa-1111",
                "pid": None, "startedAt": 1}]
        self.env["FAKE_AGENTS"] = json.dumps(old)
        hold = subprocess.Popen([SHIM, *CHAT, "--session-id", "cccccccc-0000"], cwd=self.hq,
                                env={**self.env, "FAKE_HOLD": "1"}, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(hold.wait)
        self.addCleanup(hold.kill)
        for _ in range(600):
            if os.path.exists(os.path.join(self.state, "chat", "zeus.json")):
                break
            time.sleep(0.1)
        go = ("W = P.watch_mod()\n"
              "print(W.relay_zeus(P.agents_all(), [('athena-app', 's9', 'вопрос')], P.now()))\n"
              "print(P._attach('perm').relay({'id': 'perm-1', 'deadline': P.now() + 600}))")
        self.assertEqual(self.py(go).split(), ["False", "False"])
        self.assertFalse(os.path.exists(mark))
        hold.kill()
        hold.wait()
        self.assertEqual(self.py(go).split(), ["True", "True"])  # чат закрыт — передача идёт, как раньше
        self.assertTrue(os.path.exists(mark))

    def test_role_refuses_without_hooks_or_other_account(self):
        for flag in ("--safe-mode", "--bare"):
            self.assertIn(flag, self.refused(args=[*CHAT, flag]))
            self.unchanged(self.plain, [*CHAT, flag])
        self.env["CLAUDE_CONFIG_DIR"] = os.path.join(self.root, "other")
        self.assertIn("другой аккаунт", self.refused())
        self.env["CLAUDE_CONFIG_DIR"] = os.path.join(self.home, ".claude")
        r, _ = self.run_shim(self.proj, CHAT)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_failure(self):
        kit = os.path.join(self.root, "kit")
        for f in ("bin/pantheon-claude", "lib/chat_shim.py", "lib/find-python.sh"):
            os.makedirs(os.path.dirname(os.path.join(kit, f)), exist_ok=True)
            shutil.copy(os.path.join(ROOT, f), os.path.join(kit, f))
        write(os.path.join(kit, "lib", "pantheon.py"), "raise RuntimeError('сломан')\n")
        broken = os.path.join(kit, "bin", "pantheon-claude")
        r, _ = self.run_shim(self.proj, CHAT, shim=broken)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("без роли не открываю", r.stderr)
        r, got = self.run_shim(self.plain, CHAT, shim=broken)
        self.assertEqual((r.returncode, got["argv"]), (0, CHAT), r.stderr)
        self.assertIn("как есть", r.stderr)
        write(os.path.join(self.state, "domains.json"), "{сломан")
        self.assertIn("pantheon domains build", self.refused())
        r, got = self.run_shim(self.plain, CHAT)
        self.assertEqual((r.returncode, got["argv"]), (0, CHAT), r.stderr)

    def test_refusal_is_visible_in_chat(self):
        lines = [{"type": "control_request", "request_id": "r1", "request": {"subtype": "initialize"}},
                 {"type": "user", "uuid": "u1", "message": {"role": "user", "content": "привет"}}]
        tab = {"name": "athena-app", "kind": "interactive", "sessionId": "s2", "pid": 1}
        # ответы с чужим session_id Orca отбрасывает; номер отщеплённого разговора заранее не известен
        code = "import json, sys; sys.path.insert(0, sys.argv[1]); import chat_shim; print(chat_shim.session_of(sys.argv[2:]))"
        for args, want in ((["--resume", "S2"], "S2"), (["--resume=S3"], "S3"), (["-r", "S7"], "S7"),
                           (["--resume", "S4", "--fork-session", "--session-id", "S5"], "S5"),
                           (["--resume", "S6", "--fork-session"], None), (["--", "--session-id", "S8"], None)):
            r = subprocess.run([sys.executable, "-I", "-c", code, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"), *args],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = r.stdout.strip()
            self.assertTrue(got == want if want else got and got not in args, (args, got))
        for extra, sid in ((["--session-id", "S1"], "S1"), ([], None)):
            r = subprocess.run([SHIM, *CHAT, *extra], cwd=self.proj, env={**self.env, "FAKE_AGENTS": json.dumps([tab])},
                               input="".join(json.dumps(x) + "\n" for x in lines), capture_output=True, text=True, timeout=120)
            out = [json.loads(x) for x in r.stdout.splitlines()]
            self.assertEqual(r.returncode, 1)
            self.assertEqual([x["type"] for x in out], ["control_response", "system", "user", "assistant", "result"])
            self.assertEqual(out[0]["response"]["request_id"], "r1")
            self.assertEqual((out[2]["uuid"], out[4]["user_message_uuid"]), ("u1", "u1"))
            self.assertIn("во вкладке", out[3]["message"]["content"][0]["text"])
            ids = {x["session_id"] for x in out[1:]}
            self.assertEqual(len(ids), 1)
            self.assertTrue(sid is None or ids == {sid}, ids)

    def test_no_python(self):
        kit = os.path.join(self.root, "nopy")
        os.makedirs(os.path.join(kit, "bin"))
        shutil.copy(SHIM, os.path.join(kit, "bin", "pantheon-claude"))
        write(os.path.join(kit, "lib", "find-python.sh"), 'find_python() { return 1; }\nNO_PYTHON_MSG="нет Python"\n')
        shim = os.path.join(kit, "bin", "pantheon-claude")
        r, got = self.run_shim(self.plain, CHAT, shim=shim)
        self.assertEqual((r.returncode, got["argv"]), (0, CHAT), r.stderr)
        for cwd in (self.proj, self.hq, self.task):
            r, _ = self.run_shim(cwd, CHAT, shim=shim)
            self.assertEqual((r.returncode, r.stdout), (1, ""), cwd)
            self.assertIn("папка роли", r.stderr)
        self.no_python_answers(shim)
        link = os.path.join(self.root, "link")  # в реестре ссылка на папку
        os.symlink(self.proj, link)
        os.remove(os.path.join(self.state, "domains.json"))
        write(os.path.join(self.hq, "directions.toml"), f'[[direction]]\nname = "athena-app"\nfolders = ["{link}"]\n')
        r, _ = self.run_shim(self.proj, CHAT, shim=shim)
        self.assertEqual(r.returncode, 1, r.stderr)
        os.chmod(os.path.join(self.hq, "directions.toml"), 0)  # не читается — отказ и в обычной папке
        r, _ = self.run_shim(self.plain, CHAT, shim=shim)
        self.assertEqual(r.returncode, 1, r.stderr)
        r, got = self.run_shim(self.proj, ["--version"], shim=shim)
        self.assertEqual((r.returncode, got["argv"]), (0, ["--version"]), r.stderr)

    def no_python_answers(self, shim):
        """metis-1734: без Python отказ виден в чате Orca, как у explain(); ввод — с пробелами в JSON и без них."""
        said = 'привет, "мир" \\ "type":"control_request", "uuid": "чужой"'
        lines = [{"type": "control_request", "request_id": "r1", "request": {"subtype": "initialize"}},
                 {"type": "control_request", "request_id": "r2", "request": {"subtype": "set_model"}},
                 {"type": "user", "session_id": "", "uuid": "u1", "message": {"role": "user", "content": said}},
                 {"type": "keep_alive"}]
        for args, want in ((["--session-id", "S1"], "S1"), (["--resume", "S2"], "S2"), (["--resume=S3"], "S3"),
                           (["-r", "S4", "--session-id=S5"], "S5"), (["--resume", "S6", "--fork-session"], None),
                           (["--", "--session-id", "S7"], None), (["--session-id", 'S"8'], None), ([], None)):
            for sep in (None, (",", ":")):
                text = "\n".join(json.dumps(x, ensure_ascii=False, separators=sep) for x in lines)
                r = subprocess.run([shim, *CHAT, *args], cwd=self.proj, env=self.env, input=text, capture_output=True,
                                   text=True, timeout=120)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn("папка роли", r.stderr)
                out = [json.loads(x) for x in r.stdout.splitlines()]
                self.assertEqual([x["type"] for x in out],
                                 ["control_response", "control_response", "system", "user", "assistant", "result"])
                self.assertEqual([x["response"]["request_id"] for x in out[:2]], ["r1", "r2"])
                self.assertEqual((out[0]["response"]["response"]["models"], out[1]["response"]["response"]), ([], {}))
                self.assertEqual((out[2]["subtype"], out[2]["cwd"]), ("init", self.proj))
                self.assertEqual((out[3]["uuid"], out[3]["isReplay"], out[3]["message"]["content"]), ("u1", True, said))
                self.assertIn("Пантеон не открыл роль в этом чате: нет Python", out[4]["message"]["content"][0]["text"])
                self.assertEqual((out[5]["user_message_uuid"], out[5]["result"]),
                                 ("u1", out[4]["message"]["content"][0]["text"]))
                ids = {x["session_id"] for x in out[2:]}
                self.assertEqual(len(ids), 1)
                sid = ids.pop()
                if want:
                    self.assertEqual(sid, want)
                else:
                    self.assertRegex(sid, r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-8[0-9a-f]{3}-[0-9a-f]{12}$")
                self.assertEqual(len({x["uuid"] for x in out[2:]}), 4)

        # не потоковый вызов: сразу отказ, ввод не читаем — он здесь не кончается
        rd, wr = os.pipe()
        try:
            r = subprocess.run([shim, "mcp", "list"], cwd=self.proj, env=self.env, stdin=rd, capture_output=True,
                               text=True, timeout=30)
        finally:
            os.close(rd)
            os.close(wr)
        self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)

    def test_shim_is_not_called_instead_of_claude(self):
        d = os.path.join(self.root, "loop")
        os.makedirs(d)
        os.symlink(SHIM, os.path.join(d, "claude"))
        r, got = self.run_shim(self.plain, CHAT, env={"PATH": d + os.pathsep + self.env["PATH"]})
        self.assertEqual((r.returncode, got["argv"]), (0, CHAT), r.stderr)


if __name__ == "__main__":
    done = unittest.main(exit=False).result
    bad = len(done.failures) + len(done.errors) + len(done.unexpectedSuccesses)
    print(f"тестов: {done.testsRun}, не прошло: {bad}", flush=True)  # строку итога ждёт run-tests.py
    sys.exit(1 if bad or not done.testsRun else 0)
