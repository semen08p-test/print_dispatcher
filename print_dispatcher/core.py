"""
Pure scheduling core (F-04 / F-05).

No GUI, no DB, no side effects, no mutation of input collections.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence, Literal


Printer = Literal["A", "B"]


class RuleError(ValueError):
    """Invalid input for the scheduling rule."""


@dataclass(frozen=True)
class ScheduleResult:
    assignments: List[Printer]
    end_minute: int
    # per-order details useful for UI/tests
    starts: List[int]
    ends: List[int]
    printers: List[Printer]

    def as_compact(self) -> dict:
        return {
            "assignments": list(self.assignments),
            "end_minute": self.end_minute,
        }


def schedule_orders(
    start_a: int,
    start_b: int,
    durations: Sequence[int],
    *,
    version: Literal["v1", "v2"] = "v1",
) -> ScheduleResult:
    """
    Assign each order to printer A or B.

    Inputs:
      - start_a, start_b: initial busy counters (minutes from shift start), >= 0 integers
      - durations: list of positive integer durations in minutes, non-empty
      - version: 'v1' (tie -> A) or 'v2' (tie -> B)

    Output:
      ScheduleResult with per-order printer and overall end minute.

    Raises:
      RuleError on invalid input.
    """
    if not isinstance(start_a, int) or not isinstance(start_b, int):
        raise RuleError("Время занятости принтеров должно быть целым числом минут.")
    if start_a < 0 or start_b < 0:
        raise RuleError("Время занятости принтеров не может быть отрицательным.")
    if not isinstance(durations, (list, tuple)):
        raise RuleError("Список длительностей должен быть списком.")
    if len(durations) == 0:
        raise RuleError("Очередь заказов не должна быть пустой.")
    for i, d in enumerate(durations, start=1):
        if not isinstance(d, int):
            raise RuleError(f"Длительность заказа #{i} должна быть целым числом минут.")
        if d <= 0:
            raise RuleError(f"Длительность заказа #{i} должна быть положительной.")

    # Work on copies; never mutate input.
    a = int(start_a)
    b = int(start_b)
    assignments: List[Printer] = []
    starts: List[int] = []
    ends: List[int] = []

    for d in durations:
        if a < b:
            chosen: Printer = "A"
        elif b < a:
            chosen = "B"
        else:
            chosen = "A" if version == "v1" else "B"

        if chosen == "A":
            s = a
            e = a + d
            a = e
        else:
            s = b
            e = b + d
            b = e
        assignments.append(chosen)
        starts.append(s)
        ends.append(e)

    return ScheduleResult(
        assignments=assignments,
        end_minute=max(a, b),
        starts=starts,
        ends=ends,
        printers=list(assignments),
    )


def format_schedule(result: ScheduleResult) -> str:
    letters = ", ".join(result.assignments)
    return f"{letters}; конец на минуте {result.end_minute}"


def schedule_with_downtime(
    start_a: int,
    start_b: int,
    durations: Sequence[int],
    *,
    version: Literal["v1", "v2"] = "v1",
    downtime_printer: Printer | None = None,
    downtime_from: int = 0,
    downtime_until: int = 0,
    current_minute: int = 0,
    started: Sequence[dict] | None = None,
) -> dict:
    """
    Extended planning for F-06.

    - started: list of dicts for already-started jobs (not moved):
        {"printer": "A"/"B", "start": int, "duration": int}
      They occupy their printer until max(start+duration, current_minute).
    - downtime_printer: printer unavailable from downtime_from to downtime_until.
      Only affects not-started jobs; started jobs are not changed.
    - current_minute: planning point for remaining jobs.
    - remaining jobs are scheduled in the given order, respecting printer availability
      (end of started job on that printer and downtime window).

    Returns dict with assignments/details and first job that does not fit (caller can compute).
    """
    if downtime_printer not in (None, "A", "B"):
        raise RuleError("Неверный принтер простоя.")
    for name, val in ("downtime_from", downtime_from), ("downtime_until", downtime_until), ("current_minute", current_minute):
        if not isinstance(val, int) or val < 0:
            raise RuleError(f"Поле {name} должно быть неотрицательным целым числом.")
    if downtime_printer is not None and downtime_until < downtime_from:
        raise RuleError("Конец простоя не может быть раньше начала.")

    # base availability from counters/current minute
    a = max(int(start_a), int(current_minute))
    b = max(int(start_b), int(current_minute))

    started = list(started or [])
    for job in started:
        p = job.get("printer")
        s = int(job.get("start", 0))
        d = int(job.get("duration", 0))
        if p not in ("A", "B") or d <= 0 or s < 0:
            raise RuleError("Некорректная запись уже начатой работы.")
        end = s + d
        if p == "A":
            a = max(a, end)
        else:
            b = max(b, end)

    def available(printer: Printer, ready: int) -> int:
        # printer can start no earlier than ready; also not during downtime
        t = ready
        if downtime_printer == printer:
            # if ready falls inside downtime, push to downtime_until
            if downtime_from <= t < downtime_until:
                t = downtime_until
            # also if t < downtime_from but job would start at t (we only set start=t) it's fine;
            # downtime blocks starts inside window.
        return t

    # For not-started jobs we must also ensure start is not inside downtime.
    # The assignment rule uses "who frees earlier" (effective availability).
    assignments = []
    starts = []
    ends = []
    for i, d in enumerate(durations):
        if not isinstance(d, int) or d <= 0:
            raise RuleError(f"Длительность заказа #{i+1} должна быть положительной.")
        ea = available("A", a)
        eb = available("B", b)
        if ea < eb:
            chosen = "A"
        elif eb < ea:
            chosen = "B"
        else:
            chosen = "A" if version == "v1" else "B"
        s = ea if chosen == "A" else eb
        e = s + d
        if chosen == "A":
            a = e
        else:
            b = e
        assignments.append(chosen)
        starts.append(s)
        ends.append(e)

    return {
        "assignments": assignments,
        "starts": starts,
        "ends": ends,
        "end_minute": max(a, b),
    }
