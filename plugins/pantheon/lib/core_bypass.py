"""PR ядра защит, слитый мимо Touch ID, — владельцу сразу (metis-1712).

Обычный PR владелец вправе слить где угодно (сайт GitHub, приложение): его задачу закрывает autoclose, тревоги нет. PR
ядра latark/agent-kit сливается только по Touch ID. Проход читает кэш `pantheon autoclose fetch` (слитые PR), и у PR
ядра без согласия на его head — одна срочная тревога с номером, ссылкой и командой отката.

Доказательство Touch ID — строка `<время> merge-approve <repo>#<N> <sha>` в STATE/owner-log/merge-approve.log: проход
слияния пишет её до самого слияния, роли в owner-log не пишут, и по ней же ядро пускает шлюз guard. Журнал
logs/merge.jsonl доказательством не служит. Срока у строки здесь нет: владелец подтвердил ровно эти байты.

Поле core кэша верно только при False. True там значит и «не сверить без сети» (любая правка pantheon.py), поэтому PR
уточняется у gh один раз. gh не ответил или журнал не читается — PR ждёт в pending следующего прохода; дольше
UNKNOWN_AFTER — одна обычная тревога, а проверка идёт дальше. Первый проход только ставит since: старые PR не трогает.
"""
import json
import os
import re

REPO = "latark/agent-kit"
BASE = "main"             # PR в другую ветку дойдёт до main своим PR — его и проверим
GRACE = 120               # с после слияния: строка согласия могла запоздать — ждём следующий проход
UNKNOWN_AFTER = 6 * 3600  # с: дольше «не знаю, ядро ли» — сказать владельцу
KEEP = 500                # решённых PR в состоянии (в кэше — до 100)
CALL_TIMEOUT = 30         # с на один запрос gh
SHA_RE = re.compile(r"[0-9a-f]{40}")


def approvals(path, line_re):
    """Согласия Touch ID → {(repo, N, sha)}. Журнала ещё нет — пусто; ссылка вместо файла или папки, сбой чтения —
    None: «не знаю», а не «согласия нет»."""
    if os.path.islink(os.path.dirname(path)):
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return set()
    except OSError:
        return None
    hits = (line_re.fullmatch(ln.strip()) for ln in lines)
    return {(m.group(2).lower(), int(m.group(3)), m.group(4)) for m in hits if m}


class Probe:
    """Уточнение у gh: задел ли слитый PR ядро. A — модуль autoclose (gh, шлюз), core — is_core, left() — остаток
    времени прохода, с. Правило то же, что у шлюза guard: его пути и sandbox_build_changes."""

    def __init__(self, A, gate, core, env, left):
        self.A, self.gate, self.core, self.env, self.left = A, gate, core, env, left

    def text(self, *args):
        room = min(CALL_TIMEOUT, self.left())
        return self.A.gh_text(["api", *args], self.env, timeout=room) if room > 1 else None

    def files(self, n, count):
        """Файлы PR [{filename, previous_filename, status}] — все count штук, иначе None."""
        out = self.text(f"repos/{REPO}/pulls/{n}/files?per_page=100", "--paginate", "--jq",
                        ".[] | {filename, previous_filename, status} | tojson")
        try:
            rows = [json.loads(ln) for ln in (out or "").splitlines() if ln.strip()]
        except ValueError:
            return None
        ok = all(isinstance(r, dict) and isinstance(r.get("filename"), str) for r in rows)
        return rows if rows and ok and len(rows) == count else None

    def build(self, want, base, head):
        """Правка файла сборки окон want задела саму сборку: True, False или None — gh не ответил."""
        mb = (self.text(f"repos/{REPO}/compare/{base}...{head}", "--jq", ".merge_base_commit.sha") or "").strip()
        if not SHA_RE.fullmatch(mb) or mb == head:  # base уже со слиянием — сравнивать не с чем
            return None
        blobs = [self.text(f"repos/{REPO}/contents/{want}?ref={ref}", "-H", "Accept: application/vnd.github.raw")
                 for ref in dict.fromkeys((mb, head, base))]
        if any(b is None for b in blobs):
            return None
        got = self.gate.sandbox_build_changes(*blobs, path=want)
        return got is None or bool(got)

    def __call__(self, n):
        """→ (ядро: True, False или None — не узнать, head слияния или "")."""
        try:
            pr = json.loads(self.text(f"repos/{REPO}/pulls/{n}") or "null")
            head, base, count = pr["head"]["sha"], pr["base"]["sha"], pr["changed_files"]
        except (ValueError, KeyError, TypeError):
            return None, ""
        if not all(isinstance(s, str) and SHA_RE.fullmatch(s) for s in (head, base)):
            return None, ""
        rows = self.files(n, count)
        if rows is None:
            return None, head
        paths = [p for r in rows for p in (r["filename"], r.get("previous_filename")) if p]
        if any(self.core(p) for p in paths):
            return True, head
        norm = self.A._norm_path
        roots = [w for w in self.gate.BUILD_ROOTS if any(norm(p) == norm(w) for p in paths)]
        if any(not any(r["filename"] == w and r.get("status") == "modified" for r in rows) for w in roots):
            return True, head  # файл сборки удалён, переименован или в другом регистре — ядро, как у шлюза
        got = [self.build(w, base, head) for w in roots]
        return (True if True in got else None if None in got else False), head


def verdict(row, ok, probe):
    """→ (исход, head): "ok" — обычный PR или согласие есть, "bypass" — ядро без согласия, "unknown" — не узнать."""
    n, head = row["number"], str(row.get("head") or "")
    if row.get("core") is False or row.get("base") not in (None, "", BASE):
        return "ok", head
    if ok is None:
        return "unknown", head
    if (REPO, n, head) in ok:
        return "ok", head
    core, got = probe(n)
    head = got or head
    if core is None:
        return "unknown", head
    return ("bypass" if core and (REPO, n, head) not in ok else "ok"), head


def bypass_text(n, head):
    return (f"КРИТИЧНО: PR ядра защит {REPO}#{n} слит мимо Touch ID — согласия на head {head[:12]} в журнале нет: "
            f"https://github.com/{REPO}/pull/{n} . Слили не вы — откат: `gh pr revert {n} -R {REPO}`")


def unknown_text(n):
    return (f"слитый PR {REPO}#{n}: больше {UNKNOWN_AFTER // 3600} ч не узнать, ядро ли это и был ли Touch ID (gh не "
            f"отвечает или журнал согласий не читается): https://github.com/{REPO}/pull/{n} — проверка продолжается")


def _rows(cache, st, A):
    """{номер: строка кэша} — ждущие из прошлых проходов и новые слитые после since; свежая строка кэша главнее."""
    out = {int(n): w["row"] for n, w in st["pending"].items()}
    merged = cache.get("merged") if isinstance(cache.get("merged"), dict) else {}
    for row in [r for repo, rows in merged.items() if repo.lower() == REPO for r in rows or []]:
        ts = A.merged_ts(row.get("mergedAt"))
        n = row.get("number")
        if isinstance(n, int) and ts is not None and ts >= st["since"] and str(n) not in st["done"]:
            out[n] = {k: row.get(k) for k in ("number", "mergedAt", "head", "base", "core")}
    return out


def run(cache_file, state_file, approve_file, t, A, core, env, left, alert):
    """Один проход. alert(ключ, значение, текст, срочно) — тревога один раз на значение. → строки журнала прохода."""
    st = A.load_state(state_file)
    if not isinstance(st.get("since"), (int, float)):
        A.save_state(state_file, {"since": t, "done": [], "pending": {}})
        return []
    gate = A.load_gate()
    if gate is None:
        raise RuntimeError("шлюз guard не загрузился — признак ядра взять неоткуда")
    st = {"since": st["since"], "done": list(st.get("done") or []), "pending": dict(st.get("pending") or {})}
    probe, log = Probe(A, gate, core, env, left), []
    ok = approvals(approve_file, gate.APPROVE_RE)
    for n, row in sorted(_rows(A.load_state(cache_file), st, A).items()):
        got, head = verdict(row, ok, probe)
        first = (st["pending"].get(str(n)) or {}).get("first", t)
        if got == "unknown" or got == "bypass" and t - A.merged_ts(row["mergedAt"]) < GRACE:
            st["pending"][str(n)] = {"row": row, "first": first}
            if got == "unknown" and t - first > UNKNOWN_AFTER:
                alert(f"core-bypass-unknown-{REPO}#{n}", "1", unknown_text(n), False)
            continue
        if got == "bypass":  # сначала тревога, потом «решён»: сбой между ними повторит проверку, а не потеряет её
            alert(f"core-bypass-{REPO}#{n}", head, bypass_text(n, head), True)
            log.append(f"PR ядра {REPO}#{n} слит мимо Touch ID — тревога")
        st["pending"].pop(str(n), None)
        st["done"].append(str(n))
        st["done"] = st["done"][-KEEP:]
        A.save_state(state_file, st)
    A.save_state(state_file, st)
    return log
