import json
from db import connect, log_event, utc_now
from service import _json, _d, _get_command, _store_command, ServiceError, rebuild_plan
from core import schedule_orders, RuleError


def complete_order(order_code: str, *, actor: str = "Лаборант", command_id: str | None = None, actual_minutes: int | None = None, version: str = "v1"):
    """F-02: close work, record actual duration, reschedule not-started if differs."""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if command_id:
            ex = _get_command(conn, command_id)
            if ex:
                conn.rollback(); return json.loads(ex["response_json"])
        row = conn.execute(
            """SELECT o.*, a.printer_code, a.start_min, a.end_min
               FROM orders o LEFT JOIN assignments a ON a.order_code=o.code AND a.is_active=1
               WHERE o.code=?""", (order_code,)).fetchone()
        if not row:
            raise ServiceError("Заказ не найден.", code="not_found", status=404)
        o = _d(row)
        if o["status"] != "printing":
            raise ServiceError("Завершить можно только заказ в статусе 'печать' (printing).", code="invalid_state")
        plan_minutes = int(o["minutes"])
        fact = int(actual_minutes) if actual_minutes is not None else plan_minutes
        if fact <= 0:
            raise ServiceError("Фактическая длительность должна быть положительной.", code="bad_request")

        old_status = o["status"]
        conn.execute("UPDATE orders SET status='done' WHERE code=?", (order_code,))
        now = utc_now()
        conn.execute(
            "INSERT INTO releases(order_code, actual_start_min, actual_end_min, outcome, fact_minutes, created_at) VALUES(?,?,?,?,?,?)",
            (order_code, o.get("start_min"), (int(o["start_min"]) + fact) if o.get("start_min") is not None else None, "done", fact, now),
        )

        shifted_info = None
        if fact != plan_minutes and o.get("printer_code") and o.get("start_min") is not None:
            # shift not-started orders on same shift that come after this order on same printer by delta
            delta = fact - plan_minutes
            # Move subsequent assignments (not started) on the same printer and also adjust other printer? 
            # Spec: "сдвиньте ещё не начатые работы по правилам очереди. Покажите первый заказ, который перестал помещаться в смену."
            # Simplest compliant approach: update this assignment end, then rebuild remaining not-started using current availability.
            # But rebuild_plan uses order.minutes (planned). For a minimal implementation we adjust availability by rebuilding with
            # a temporary override: set printer available_from to actual end for that printer.
            # We'll store actual end as printer availability hint via a downtime-like adjustment using meta isn't clean.
            # Instead: adjust the assignment end_min for this order and then rebuild plan for remaining queued/assigned orders
            # using effective starts derived from max(current assignments ends, actual end).
            conn.execute("UPDATE assignments SET end_min=? WHERE order_code=? AND is_active=1", (int(o["start_min"]) + fact, order_code))
            # also update printer available_from to reflect actual release? Not exactly. We'll do a custom rebuild below after commit.
            shifted_info = {"delta_min": delta, "actual_minutes": fact, "plan_minutes": plan_minutes}

        log_event(conn, actor_profile=actor, object_type="order", object_id=order_code, action="complete_print",
                  old_state=_json({"status": old_status, "plan_minutes": plan_minutes}),
                  new_state=_json({"status": "done", "fact_minutes": fact}), result="ok",
                  reason=None)
        resp = {"ok": True, "order_code": order_code, "old_status": old_status, "new_status": "done", "fact_minutes": fact, "plan_minutes": plan_minutes, "shifted": shifted_info}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=order_code, actor=actor, action="complete_print",
                           body={"order_code": order_code, "actual_minutes": fact}, response=resp, status="ok")
        conn.commit()
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()

    # Rebuild remaining plan if actual differed (F-02)
    plan = None
    if shifted_info:
        plan = rebuild_plan_after_actual(o["shift_code"], actor=actor, version=version)
        resp["plan"] = plan
        # determine first order that no longer fits shift
        try:
            conn2 = connect()
            shift = conn2.execute("SELECT duration_min FROM shifts WHERE code=?", (o["shift_code"],)).fetchone()
            limit = int(shift["duration_min"]) if shift else None
            if limit is not None and plan and plan.get("ok"):
                bad = [a for a in plan.get("assignments", []) if int(a["end_min"]) > limit]
                resp["first_overflow"] = bad[0] if bad else None
            conn2.close()
        except Exception:
            pass
    return resp


def rebuild_plan_after_actual(shift_code: str, *, actor: str = "Лаборант", version: str = "v1"):
    """Rebuild not-started assignments using actual ends of done/printing orders as availability."""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        shift = conn.execute("SELECT * FROM shifts WHERE code=?", (shift_code,)).fetchone()
        if not shift:
            conn.rollback(); return {"ok": False, "error": "Смена не найдена"}
        printers = {r["code"]: _d(r) for r in conn.execute("SELECT * FROM printers").fetchall()}
        avail = {
            "A": int(printers.get("A", {}).get("available_from_min", 0)),
            "B": int(printers.get("B", {}).get("available_from_min", 0)),
        }
        # consider active assignments for printing orders and done orders with actual end
        rows = conn.execute("""
            SELECT o.code, o.status, o.minutes, a.printer_code, a.start_min, a.end_min,
                   (SELECT r.fact_minutes FROM releases r WHERE r.order_code=o.code ORDER BY r.id DESC LIMIT 1) as fact_minutes
            FROM orders o
            LEFT JOIN assignments a ON a.order_code=o.code AND a.is_active=1
            WHERE o.shift_code=? AND o.status IN ('printing','done','assigned','queued')
            ORDER BY o.queue_order, o.code
        """, (shift_code,)).fetchall()
        remaining = []
        for r in rows:
            d = _d(r)
            if d["status"] == "printing" and d["printer_code"]:
                # started: fixed; use planned end (or start+minutes)
                end = int(d["end_min"]) if d["end_min"] is not None else int(d["start_min"]) + int(d["minutes"])
                avail[d["printer_code"]] = max(avail[d["printer_code"]], end)
            elif d["status"] == "done" and d["printer_code"]:
                # use actual end if known
                if d["fact_minutes"] is not None and d["start_min"] is not None:
                    end = int(d["start_min"]) + int(d["fact_minutes"])
                elif d["end_min"] is not None:
                    end = int(d["end_min"])
                else:
                    end = None
                if end is not None:
                    avail[d["printer_code"]] = max(avail[d["printer_code"]], end)
            elif d["status"] in ("queued", "assigned"):
                remaining.append(d)

        durations = [int(o["minutes"]) for o in remaining]
        if durations:
            plan = schedule_orders(avail["A"], avail["B"], durations, version="v2" if version == "v2" else "v1")
        else:
            class _R: assignments=[]; starts=[]; ends=[]; end_minute=max(avail["A"],avail["B"])
            plan = _R()

        for o in remaining:
            conn.execute("UPDATE assignments SET is_active=0 WHERE order_code=? AND is_active=1", (o["code"],))
        for o, pr, smin, emin in zip(remaining, plan.assignments, plan.starts, plan.ends):
            conn.execute(
                """INSERT INTO assignments(shift_code, printer_code, order_code, start_min, end_min, is_active, plan_version)
                   VALUES(?,?,?,?,?,1,1)""",
                (shift_code, pr, o["code"], int(smin), int(emin)),
            )
            conn.execute("UPDATE orders SET status='assigned' WHERE code=? AND status='queued'", (o["code"],))
        log_event(conn, actor_profile=actor, object_type="shift", object_id=shift_code, action="rebuild_after_actual",
                  old_state=None, new_state=_json({"avail": avail, "remaining": len(remaining)}), result="ok", reason=None)
        resp = {"ok": True, "shift_code": shift_code, "version": version, "assignments": [
            {"order_code": o["code"], "printer": pr, "start_min": int(s), "end_min": int(e)}
            for o, pr, s, e in zip(remaining, plan.assignments, plan.starts, plan.ends)
        ], "end_minute": plan.end_minute, "availability_used": avail}
        conn.commit()
        return resp
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()
