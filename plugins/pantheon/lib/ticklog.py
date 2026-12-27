"""Длительность планового прохода целиком (metis-1629, пункт 15): строка «начало конец секунды» в STATE/tick-runs.log.

Начало и конец — unix-время (P.now), секунды — по монотонным часам: перевод часов и сон Mac их не портят. Строка
пишется и при раннем выходе (пауза, битый schedule.toml), и при ошибке прохода; убитый проход (SIGKILL) строки не
оставляет, проход, не получивший блокировку tick, — тоже. Журнал держит больше недели (около 14 000 проходов).
Читает свод недели — lib/metrics_speed.py. Сбой записи проход не роняет.
Тесты: test_tick_len.py, раздел скорости — test_metrics.py.
"""
import contextlib
import time

# P — модуль pantheon: его ставит загрузчик pantheon._attach до выполнения файла, «P = None» здесь затёр бы его.

__all__ = ["tick_len"]
LOG = "tick-runs.log"


@contextlib.contextmanager
def tick_len(got):
    """Замерить тело with и дописать строку; got — взята ли блокировка прохода (нет — ничего не пишем)."""
    start, mono = P.now(), time.monotonic()
    try:
        yield
    finally:
        if got:
            with contextlib.suppress(OSError):
                with open(P.path(LOG), "a", encoding="utf-8") as fh:
                    fh.write(f"{start:.0f} {P.now():.0f} {time.monotonic() - mono:.1f}\n")
                P.trim_log(P.path(LOG), limit=600_000, keep=400_000, whole_lines=True)
