import json
import csv
import io
import hashlib
from pathlib import Path
from typing import Any
from datetime import datetime

from db import connect, init_db, log_event, utc_now, get_schema_version, DB_PATH
from core import schedule_orders, RuleError


def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _d(row):
    return dict(row) if row is not None else None


class ServiceError(Exception):
    def __init__(self, message: str, *, code: str = "bad_request", details: Any = None, status: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details
        self.status = status

# --- P-05 debug failure injection (for acceptance/demo tests) ---
_fail_once = {"name": None}

def arm_fail_once(name: str | None):
    _fail_once["name"] = name
    return {"ok": True, "armed": name}

def _maybe_fail(name: str):
    if _fail_once.get("name") == name:
        _fail_once["name"] = None
        raise RuntimeError(f"Simulated failure after first write ({name})")


def init():
    init_db()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_seed(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_seed(conn):
    if not conn.execute("SELECT 1 FROM shifts WHERE code='S1'").fetchone():
        conn.execute("INSERT INTO shifts(code, shift_date, duration_min) VALUES('S1','2026-12-16',480)")
    if not conn.execute("SELECT 1 FROM shifts WHERE code='S2'").fetchone():
        conn.execute("INSERT INTO shifts(code, shift_date, duration_min) VALUES('S2','2026-12-17',480)")
    for code, name in [("A", "Принтер A"), ("B", "Принтер B")]:
        if not conn.execute("SELECT 1 FROM printers WHERE code=?", (code,)).fetchone():
            conn.execute("INSERT INTO printers(code,name,available_from_min,is_active) VALUES(?,?,0,1)", (code, name))


# ---- command dedupe ----

def _body_hash(body: Any) -> str:
    return hashlib.sha256(_json(body).encode("utf-8")).hexdigest()


def _get_command(conn, command_id: str):
    row = conn.execute("SELECT * FROM commands WHERE command_id=?", (command_id,)).fetchone()
    return _d(row) if row else None


def _store_command(conn, *, command_id: str, case_id: str | None, actor: str | None, action: str, body: Any, response: Any, status: str):
    conn.execute(
        """INSERT INTO commands(command_id, case_id, actor, action, body_json, body_hash, response_json, status, created_at)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (command_id, case_id, actor, action, _json(body), _body_hash(body), _json(response), status, utc_now()),
    )


def _check_command_conflict(conn, command_id: str | None, body: Any):
    """P-09: same command_id + same body => return stored response; same id + different body => conflict."""
    if not command_id:
        return None
    ex = _get_command(conn, command_id)
    if not ex:
        return None
    old_hash = ex.get("body_hash")
    new_hash = _body_hash(body)
    same = (old_hash == new_hash) if old_hash else (ex.get("body_json") == _json(body))
    if same:
        return {"replay": True, "response": json.loads(ex["response_json"])}
    return {"replay": False, "conflict": True, "existing": ex}


# ---- reads ----

def diagnostics():
    conn = connect()
    try:
        last_cmd = conn.execute("SELECT command_id, action, status, created_at FROM commands ORDER BY created_at DESC LIMIT 1").fetchone()
        last_err = conn.execute("SELECT reason, ts, action, object_id FROM events WHERE result='error' ORDER BY event_no DESC LIMIT 1").fetchone()
        return {
            "ok": True,
            "schema_version": get_schema_version(),
            "db_path": str(DB_PATH),
            "last_command": _d(last_cmd),
            "last_error": _d(last_err),
        }
    finally:
        conn.close()


def list_shifts():
    conn = connect()
    try:
        return [_d(r) for r in conn.execute("SELECT * FROM shifts ORDER BY code").fetchall()]
    finally:
        conn.close()


def list_printers():
    conn = connect()
    try:
        return [_d(r) for r in conn.execute("SELECT * FROM printers ORDER BY code").fetchall()]
    finally:
        conn.close()


def list_orders(shift_code: str | None = None, status: str | None = None, printer: str | None = None, q: str | None = None):
    conn = connect()
    try:
        sql = """
        SELECT o.*, a.printer_code, a.start_min, a.end_min, a.is_active as assignment_active
        FROM orders o
        LEFT JOIN assignments a ON a.order_code=o.code AND a.is_active=1
        WHERE 1=1
        """
        params = []
        if shift_code:
            sql += " AND o.shift_code=?"; params.append(shift_code)
        if status:
            sql += " AND o.status=?"; params.append(status)
        if printer:
            sql += " AND a.printer_code=?"; params.append(printer)
        if q:
            sql += " AND (o.code LIKE ? OR o.model LIKE ?)"; params.extend([f"%{q}%", f"%{q}%"])
        sql += " ORDER BY o.shift_code, o.queue_order, o.code"
        rows = conn.execute(sql, params).fetchall()
        return [_d(r) for r in rows]
    finally:
        conn.close()


def get_order(code: str):
    conn = connect()
    try:
        row = conn.execute("""
            SELECT o.*, a.printer_code, a.start_min, a.end_min, a.is_active as assignment_active
            FROM orders o LEFT JOIN assignments a ON a.order_code=o.code AND a.is_active=1
            WHERE o.code=?""", (code,)).fetchone()
        if not row:
            return None
        order = _d(row)
        events = conn.execute("SELECT * FROM events WHERE object_type='order' AND object_id=? ORDER BY event_no", (code,)).fetchall()
        releases = conn.execute("SELECT * FROM releases WHERE order_code=? ORDER BY id", (code,)).fetchall()
        checks = conn.execute("SELECT * FROM quality_checks WHERE order_code=? ORDER BY id", (code,)).fetchall()
        order["events"] = [_d(e) for e in events]
        order["releases"] = [_d(r) for r in releases]
        order["quality_checks"] = [_d(c) for c in checks]
        return order
    finally:
        conn.close()


def list_events(object_type: str | None = None, object_id: str | None = None, limit: int = 200):
    conn = connect()
    try:
        sql = "SELECT * FROM events WHERE 1=1"
        params = []
        if object_type:
            sql += " AND object_type=?"; params.append(object_type)
        if object_id:
            sql += " AND object_id=?"; params.append(object_id)
        sql += " ORDER BY event_no DESC LIMIT ?"; params.append(int(limit))
        return [_d(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def list_cases(kind: str | None = None):
    conn = connect()
    try:
        sql = "SELECT * FROM cases WHERE 1=1"
        params = []
        if kind:
            sql += " AND kind=?"; params.append(kind)
        sql += " ORDER BY updated_at DESC"
        rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = _d(r)
            d["payload"] = json.loads(d["payload_json"])
            out.append(d)
        return out
    finally:
        conn.close()


def get_case(case_id: str):
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if not row:
            return None
        d = _d(row)
        d["payload"] = json.loads(d["payload_json"])
        revs = conn.execute("SELECT * FROM case_revisions WHERE case_id=? ORDER BY version", (case_id,)).fetchall()
        d["revisions"] = []
        for r in revs:
            rr = _d(r); rr["payload"] = json.loads(rr["payload_json"]); d["revisions"].append(rr)
        evs = conn.execute("SELECT * FROM events WHERE object_type='case' AND object_id=? ORDER BY event_no", (case_id,)).fetchall()
        d["events"] = [_d(e) for e in evs]
        return d
    finally:
        conn.close()


# ---- planning / B operations ----

def _active_shift_orders(conn, shift_code: str):
    rows = conn.execute(
        """SELECT o.*, a.printer_code, a.start_min, a.end_min
           FROM orders o LEFT JOIN assignments a ON a.order_code=o.code AND a.is_active=1
           WHERE o.shift_code=? AND o.status IN ('queued','assigned','printing','blocked')
           ORDER BY o.queue_order, o.code""",
        (shift_code,),
    ).fetchall()
    return [_d(r) for r in rows]


def _shift_duration(conn, shift_code: str) -> int:
    row = conn.execute("SELECT duration_min FROM shifts WHERE code=?", (shift_code,)).fetchone()
    if not row:
        raise ServiceError(f"Смена {shift_code} не найдена.", code="not_found", status=404)
    return int(row["duration_min"])


def rebuild_plan(shift_code: str, *, actor: str = "Лаборант", version: str = "v1", command_id: str | None = None, reason: str = "rebuild", respect_downtimes: bool = True):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"rebuild_plan","shift_code":shift_code,"version":version,"reason":reason,"respect_downtimes":respect_downtimes}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}

        shift = conn.execute("SELECT * FROM shifts WHERE code=?", (shift_code,)).fetchone()
        if not shift:
            raise ServiceError(f"Смена {shift_code} не найдена.", code="not_found", status=404)

        orders = _active_shift_orders(conn, shift_code)
        started = []
        remaining = []
        for o in orders:
            if o["status"] == "printing" and o["printer_code"] is not None and o["start_min"] is not None:
                started.append({"order_code": o["code"], "printer": o["printer_code"], "start": int(o["start_min"]), "duration": int(o["minutes"])})
            elif o["status"] in ("queued", "assigned", "blocked"):
                # blocked jobs are replanned as not-started unless still marked blocked by rule F-07; we'll clear block flags on normal rebuild
                remaining.append(o)

        printers = {r["code"]: _d(r) for r in conn.execute("SELECT * FROM printers").fetchall()}
        start_a = int(printers.get("A", {}).get("available_from_min", 0))
        start_b = int(printers.get("B", {}).get("available_from_min", 0))
        for s in started:
            end = s["start"] + s["duration"]
            if s["printer"] == "A":
                start_a = max(start_a, end)
            else:
                start_b = max(start_b, end)

        # downtime windows (active for shift). For simplicity support one active window per printer: take max to_min.
        downtime = {"A": None, "B": None}
        if respect_downtimes:
            for r in conn.execute("SELECT * FROM downtimes WHERE shift_code=? ORDER BY id", (shift_code,)).fetchall():
                d = _d(r)
                p = d["printer_code"]
                if p in downtime:
                    # keep the latest blocking window (max to_min) as effective unavailability end
                    cur = downtime[p]
                    if cur is None or int(d["to_min"]) >= int(cur["to_min"]):
                        downtime[p] = {"from_min": int(d["from_min"]), "to_min": int(d["to_min"]), "reason": d.get("reason")}

        def effective_avail(printer, ready):
            t = ready
            w = downtime.get(printer)
            if w and w["from_min"] <= t < w["to_min"]:
                t = w["to_min"]
            return t

        durations = [int(o["minutes"]) for o in remaining]
        assignments = []
        starts = []
        ends = []
        a_av = start_a
        b_av = start_b
        # schedule manually to respect downtime windows
        ver = "v2" if version == "v2" else "v1"
        for o, dur in zip(remaining, durations):
            ea = effective_avail("A", a_av)
            eb = effective_avail("B", b_av)
            if ea < eb:
                chosen = "A"
            elif eb < ea:
                chosen = "B"
            else:
                chosen = "A" if ver == "v1" else "B"
            smin = ea if chosen == "A" else eb
            # if start is before downtime starts but ends after? we don't split jobs; downtime blocks starts in window only.
            emin = smin + dur
            if chosen == "A":
                a_av = emin
            else:
                b_av = emin
            assignments.append(chosen); starts.append(smin); ends.append(emin)

        for o in remaining:
            conn.execute("DELETE FROM assignments WHERE order_code=?", (o["code"],))
        for o, pr, smin, emin in zip(remaining, assignments, starts, ends):
            conn.execute(
                """INSERT INTO assignments(shift_code, printer_code, order_code, start_min, end_min, is_active, plan_version)
                   VALUES(?,?,?,?,?,1,1)""",
                (shift_code, pr, o["code"], int(smin), int(emin)),
            )
            conn.execute("UPDATE orders SET status='assigned', is_blocked=0, block_reason=NULL WHERE code=? AND status IN ('queued','assigned','blocked')", (o["code"],))

        shift_limit = int(shift["duration_min"])
        overflow = []
        for o, pr, smin, emin in zip(remaining, assignments, starts, ends):
            if int(emin) > shift_limit:
                overflow.append({"order_code": o["code"], "printer": pr, "start_min": int(smin), "end_min": int(emin), "overflow_by": int(emin) - shift_limit})

        log_event(conn, actor_profile=actor, object_type="shift", object_id=shift_code, action="rebuild_plan",
                  old_state=None, new_state=_json({"version": ver, "remaining": len(remaining), "end_minute": max([a_av,b_av]) if (a_av or b_av) else 0, "overflow": len(overflow)}),
                  result="ok", reason=reason)

        response = {
            "ok": True,
            "shift_code": shift_code,
            "version": ver,
            "assignments": [
                {"order_code": o["code"], "printer": pr, "start_min": int(s), "end_min": int(e)}
                for o, pr, s, e in zip(remaining, assignments, starts, ends)
            ],
            "end_minute": max(a_av, b_av),
            "started_kept": started,
            "downtimes": downtime,
            "overflow": overflow,
            "first_overflow": overflow[0] if overflow else None,
        }
        if command_id:
            _store_command(conn, command_id=command_id, case_id=shift_code, actor=actor, action="rebuild_plan",
                           body=body, response=response, status="ok")
        conn.commit()
        return response
    except ServiceError as e:
        conn.rollback()
        return {"ok": False, "error": e.message, "code": e.code}
    except RuleError as e:
        conn.rollback()
        return {"ok": False, "error": str(e), "code": "rule_error"}
    except Exception as e:
        conn.rollback()
        return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()


def start_order(order_code: str, *, actor: str = "Лаборант", command_id: str | None = None):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if command_id:
            chk = _check_command_conflict(conn, command_id, {"action":"start_order","order_code":order_code})
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict", "existing_command": {"command_id": command_id, "action": chk["existing"].get("action"), "status": chk["existing"].get("status")}}
        row = conn.execute("SELECT o.*, a.printer_code, a.start_min, a.end_min FROM orders o LEFT JOIN assignments a ON a.order_code=o.code AND a.is_active=1 WHERE o.code=?", (order_code,)).fetchone()
        if not row:
            raise ServiceError("Заказ не найден.", code="not_found", status=404)
        o = _d(row)
        if o["status"] not in ("queued", "assigned"):
            raise ServiceError(f"Нельзя начать заказ в статусе '{o['status']}'.", code="invalid_state")
        if not o["printer_code"]:
            raise ServiceError("Заказ не назначен на принтер. Сначала пересчитайте план.", code="invalid_state")
        old = o["status"]
        conn.execute("UPDATE orders SET status='printing' WHERE code=?", (order_code,))
        log_event(conn, actor_profile=actor, object_type="order", object_id=order_code, action="start_print",
                  old_state=old, new_state="printing", result="ok", reason=None)
        resp = {"ok": True, "order_code": order_code, "old_status": old, "new_status": "printing"}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=order_code, actor=actor, action="start_print",
                           body={"action":"start_order","order_code":order_code}, response=resp, status="ok")
        conn.commit(); return resp
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()


def cancel_order(order_code: str, *, actor: str = "Лаборант", command_id: str | None = None, rebuild: bool = True, version: str = "v1"):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if command_id:
            chk = _check_command_conflict(conn, command_id, {"action":"cancel_order","order_code":order_code,"rebuild":rebuild,"version":version})
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
        row = conn.execute("SELECT * FROM orders WHERE code=?", (order_code,)).fetchone()
        if not row:
            raise ServiceError("Заказ не найден.", code="not_found", status=404)
        o = _d(row)
        if o["status"] == "printing":
            raise ServiceError("Нельзя отменить уже начатую печать.", code="invalid_state")
        if o["status"] in ("done", "cancelled"):
            raise ServiceError(f"Заказ уже в статусе '{o['status']}'.", code="invalid_state")
        old = o["status"]
        conn.execute("UPDATE orders SET status='cancelled' WHERE code=?", (order_code,))
        conn.execute("UPDATE assignments SET is_active=0 WHERE order_code=? AND is_active=1", (order_code,))
        log_event(conn, actor_profile=actor, object_type="order", object_id=order_code, action="cancel",
                  old_state=old, new_state="cancelled", result="ok", reason="Отмена пользователем")
        resp = {"ok": True, "order_code": order_code, "old_status": old, "new_status": "cancelled"}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=order_code, actor=actor, action="cancel",
                           body={"action":"cancel_order","order_code":order_code,"rebuild":rebuild,"version":version}, response=resp, status="ok")
        conn.commit()
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()
    # rebuild after commit (separate tx) so plan reflects cancellation
    plan = None
    if rebuild:
        plan = rebuild_plan(o["shift_code"], actor=actor, version=version, reason=f"recalc after cancel {order_code}")
    resp["plan"] = plan
    return resp
# ---- import orders (F-08) ----

def import_orders_csv(shift_code: str, csv_text: str, *, actor: str = "Начальник смены", filename: str = "upload.csv", command_id: str | None = None):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if command_id:
            chk = _check_command_conflict(conn, command_id, {"action":"import_orders_csv","shift_code":shift_code,"filename":filename,"csv_text":csv_text})
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}

        if actor != "Начальник смены":
            raise ServiceError("Импорт подтверждает только профиль 'Начальник смены'.", code="forbidden", status=403)

        if not conn.execute("SELECT 1 FROM shifts WHERE code=?", (shift_code,)).fetchone():
            raise ServiceError(f"Смена {shift_code} не найдена.", code="not_found", status=404)

        try:
            reader = csv.DictReader(io.StringIO(csv_text), delimiter=';')
        except Exception as e:
            raise ServiceError(f"Не удалось прочитать CSV: {e}", code="bad_format")
        required = ["code", "model", "minutes"]
        if reader.fieldnames is None:
            raise ServiceError("Файл пустой или без заголовка.", code="bad_format")
        fieldnames = [(fn or "").strip().lstrip("\ufeff") for fn in reader.fieldnames]
        for col in required:
            if col not in fieldnames:
                raise ServiceError(f"Отсутствует обязательная колонка '{col}'.", code="bad_format")

        rows = []
        errors = []
        for idx, raw in enumerate(reader, start=2):  # header is line 1
            row = { (k or "").strip().lstrip("\ufeff"): (v or "") for k, v in raw.items() }
            code = (row.get("code") or "").strip()
            model = (row.get("model") or "").strip()
            minutes_raw = (row.get("minutes") or "").strip()
            if not code:
                errors.append({"line": idx, "field": "code", "reason": "Код заказа обязателен."}); continue
            if not model:
                errors.append({"line": idx, "field": "model", "reason": "Обозначение модели обязательно."}); continue
            if not minutes_raw.isdigit() or int(minutes_raw) <= 0:
                errors.append({"line": idx, "field": "minutes", "reason": "Продолжительность должна быть положительным целым числом минут."}); continue
            rows.append({"line": idx, "code": code, "model": model, "minutes": int(minutes_raw)})

        if errors:
            conn.execute(
                "INSERT INTO import_log(ts, filename, actor, accepted, rejected, reason) VALUES(?,?,?,?,?,?)",
                (utc_now(), filename, actor, 0, len(rows) + len(errors), _json(errors[:5])),
            )
            log_event(conn, actor_profile=actor, object_type="import", object_id=filename, action="import_orders",
                      old_state=None, new_state=None, result="error", reason=f"Ошибки в файле: {len(errors)}")
            conn.commit()
            return {"ok": False, "error": "Файл содержит ошибки. Данные не импортированы.", "code": "validation_failed", "errors": errors}

        conflicts = []
        for r in rows:
            existing = conn.execute("SELECT * FROM orders WHERE code=?", (r["code"],)).fetchone()
            if existing:
                ex = _d(existing)
                if ex["model"] != r["model"] or int(ex["minutes"]) != r["minutes"] or ex["shift_code"] != shift_code:
                    conflicts.append({"line": r["line"], "code": r["code"], "reason": "Конфликт: код заказа уже существует с другим содержимым.", "existing": {"model": ex["model"], "minutes": ex["minutes"], "shift_code": ex["shift_code"]}})
                else:
                    conflicts.append({"line": r["line"], "code": r["code"], "reason": "Дубликат: запись с таким ключом уже существует (тот же набор).", "existing": {"model": ex["model"], "minutes": ex["minutes"], "shift_code": ex["shift_code"]}})

        if conflicts:
            has_conflict = any("Конфликт" in c["reason"] for c in conflicts)
            reason = "Конфликт ключей с другим содержимым." if has_conflict else "Повтор импорта: записи с такими кодами уже существуют."
            conn.execute(
                "INSERT INTO import_log(ts, filename, actor, accepted, rejected, reason) VALUES(?,?,?,?,?,?)",
                (utc_now(), filename, actor, 0, len(rows), reason),
            )
            log_event(conn, actor_profile=actor, object_type="import", object_id=filename, action="import_orders",
                      old_state=None, new_state=None, result="error", reason=reason)
            conn.commit()
            return {"ok": False, "error": reason, "code": "conflict", "conflicts": conflicts}

        max_q = conn.execute("SELECT COALESCE(MAX(queue_order),0) as m FROM orders WHERE shift_code=?", (shift_code,)).fetchone()["m"]
        accepted = 0
        for i, r in enumerate(rows, start=1):
            conn.execute(
                """INSERT INTO orders(code, model, minutes, queue_order, status, shift_code)
                   VALUES(?,?,?,?, 'queued', ?)""",
                (r["code"], r["model"], r["minutes"], int(max_q) + i, shift_code),
            )
            log_event(conn, actor_profile=actor, object_type="order", object_id=r["code"], action="import_create",
                      old_state=None, new_state=_json({"model": r["model"], "minutes": r["minutes"], "shift_code": shift_code}),
                      result="ok", reason=f"Импорт из {filename}")
            accepted += 1
            _maybe_fail("import_after_first_write")  # P-05

        conn.execute(
            "INSERT INTO import_log(ts, filename, actor, accepted, rejected, reason) VALUES(?,?,?,?,?,?)",
            (utc_now(), filename, actor, accepted, 0, None),
        )
        log_event(conn, actor_profile=actor, object_type="import", object_id=filename, action="import_orders",
                  old_state=None, new_state=_json({"accepted": accepted}), result="ok", reason=None)
        resp = {"ok": True, "accepted": accepted, "rejected": 0, "shift_code": shift_code, "filename": filename}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=shift_code, actor=actor, action="import_orders",
                           body={"action":"import_orders_csv","shift_code":shift_code,"filename":filename,"csv_text":csv_text}, response=resp, status="ok")
        conn.commit()
        return resp
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()

# ---- cases (A <-> B) ----

def _new_case_id():
    return "CASE-" + datetime.now().strftime("%Y%m%d%H%M%S%f")[-12:]


def create_case(*, command_id: str | None, case_id: str | None, kind: str, author: str, payload: dict):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"create_case","case_id":case_id,"kind":kind,"author":author,"payload":payload}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
        cid = case_id or _new_case_id()
        existing = conn.execute("SELECT 1 FROM cases WHERE case_id=?", (cid,)).fetchone()
        if existing:
            raise ServiceError("Дело с таким caseId уже существует.", code="conflict")
        now = utc_now()
        status = "draft_sent"  # sent to B
        conn.execute(
            """INSERT INTO cases(case_id, kind, status, version, author_profile, payload_json, created_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (cid, kind, status, 1, author, _json(payload), now, now),
        )
        conn.execute(
            """INSERT INTO case_revisions(case_id, version, status, author_profile, payload_json, created_at)
               VALUES(?,?,?,?,?,?)""",
            (cid, 1, status, author, _json(payload), now),
        )
        log_event(conn, actor_profile=author, object_type="case", object_id=cid, action="create_case",
                  old_state=None, new_state=_json({"status": status, "version": 1}), result="ok", reason=None)
        resp = {"ok": True, "case_id": cid, "version": 1, "status": status}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=cid, actor=author, action="create_case",
                           body={"action":"create_case","case_id":case_id,"kind":kind,"author":author,"payload":payload}, response=resp, status="ok")
        conn.commit(); return resp
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()


def update_case(*, command_id: str | None, case_id: str, expected_version: int | None, author: str, payload: dict, action: str = "update"):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"update_case","case_id":case_id,"expected_version":expected_version,"author":author,"payload":payload,"op":action}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
        row = conn.execute("SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if not row:
            raise ServiceError("Дело не найдено.", code="not_found", status=404)
        case = _d(row)
        if expected_version is not None and int(case["version"]) != int(expected_version):
            return {"ok": False, "error": "Версия дела устарела. Обновите данные.", "code": "version_conflict",
                    "current_case": {"case_id": case_id, "version": case["version"], "status": case["status"], "payload": json.loads(case["payload_json"])}}
        if case["status"] not in ("draft_sent", "returned", "accepted"):
            # allow edit when returned; otherwise restrict
            if case["status"] not in ("returned",):
                raise ServiceError(f"Редактирование недоступно в статусе '{case['status']}'.", code="invalid_state")
        new_version = int(case["version"]) + 1
        now = utc_now()
        new_status = "resent" if case["status"] == "returned" else case["status"]
        conn.execute("UPDATE cases SET payload_json=?, version=?, status=?, updated_at=?, author_profile=? WHERE case_id=?",
                     (_json(payload), new_version, new_status, now, author, case_id))
        conn.execute(
            """INSERT INTO case_revisions(case_id, version, status, author_profile, payload_json, created_at)
               VALUES(?,?,?,?,?,?)""",
            (case_id, new_version, new_status, author, _json(payload), now),
        )
        log_event(conn, actor_profile=author, object_type="case", object_id=case_id, action=action,
                  old_state=_json({"version": case["version"], "status": case["status"]}),
                  new_state=_json({"version": new_version, "status": new_status}), result="ok", reason=None)
        resp = {"ok": True, "case_id": case_id, "version": new_version, "status": new_status}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=case_id, actor=author, action=action,
                           body={"action":"update_case","case_id":case_id,"expected_version":expected_version,"author":author,"payload":payload,"op":action}, response=resp, status="ok")
        conn.commit(); return resp
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()


def review_case(*, command_id: str | None, case_id: str, expected_version: int | None, actor: str, action: str, reason: str | None = None):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"review_case","case_id":case_id,"expected_version":expected_version,"actor":actor,"review_action":action,"reason":reason}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
        row = conn.execute("SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if not row:
            raise ServiceError("Дело не найдено.", code="not_found", status=404)
        case = _d(row)
        if expected_version is not None and int(case["version"]) != int(expected_version):
            return {"ok": False, "error": "Версия дела устарела. Обновите данные.", "code": "version_conflict",
                    "current_case": {"case_id": case_id, "version": case["version"], "status": case["status"], "payload": json.loads(case["payload_json"])}}

        action_map = {
            "accept": "accepted",
            "return": "returned",
            "reject": "rejected",
            "to_c": "sent_to_c",
        }
        if action not in action_map:
            raise ServiceError("Недопустимое действие проверки.", code="bad_request")
        new_status = action_map[action]
        now = utc_now()
        old_status = case["status"]
        conn.execute("UPDATE cases SET status=?, updated_at=? WHERE case_id=?", (new_status, now, case_id))
        log_event(conn, actor_profile=actor, object_type="case", object_id=case_id, action=f"review_{action}",
                  old_state=_json({"status": old_status, "version": case["version"]}),
                  new_state=_json({"status": new_status, "version": case["version"]}),
                  result="ok", reason=reason)
        resp = {"ok": True, "case_id": case_id, "version": case["version"], "old_status": old_status, "new_status": new_status, "reason": reason}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=case_id, actor=actor, action=f"review_{action}",
                           body={"action":"review_case","case_id":case_id,"expected_version":expected_version,"actor":actor,"review_action":action,"reason":reason}, response=resp, status="ok")
        conn.commit(); return resp
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()


# ---- quality (C) ----

def record_quality(*, command_id: str | None, order_code: str, actor: str, measured_value, unit: str, lower_bound, upper_bound, note: str | None, base_version: int = 1):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"record_quality","order_code":order_code,"actor":actor,"measured_value":measured_value,"unit":unit,"lower_bound":lower_bound,"upper_bound":upper_bound,"note":note,"base_version":base_version}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
        row = conn.execute("SELECT * FROM orders WHERE code=?", (order_code,)).fetchone()
        if not row:
            raise ServiceError("Заказ не найден.", code="not_found", status=404)
        o = _d(row)
        if o["status"] not in ("assigned", "printing", "done", "rework"):
            # allow QC after printing/done; but keep flexible
            pass
        # compute pass/fail
        try:
            mv = float(measured_value)
            lo = float(lower_bound)
            hi = float(upper_bound)
        except Exception:
            raise ServiceError("Размер и границы должны быть числами.", code="bad_request")
        if lo > hi:
            raise ServiceError("Нижняя граница не может быть больше верхней.", code="bad_request")
        deviation = 0.0
        if mv < lo:
            deviation = mv - lo
        elif mv > hi:
            deviation = mv - hi
        is_pass = 1 if (lo <= mv <= hi) else 0
        attempt = int(o.get("attempt_no") or 1)
        now = utc_now()
        conn.execute(
            """INSERT INTO quality_checks(order_code, attempt_no, measured_value, unit, lower_bound, upper_bound, deviation, is_pass, inspector, base_version, created_at, note)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (order_code, attempt, mv, unit, lo, hi, deviation, is_pass, actor, int(base_version), now, note),
        )
        new_status = "done" if is_pass else "rework"
        old_status = o["status"]
        conn.execute("UPDATE orders SET status=? WHERE code=?", (new_status, order_code))
        conn.execute("INSERT INTO releases(order_code, actual_start_min, actual_end_min, outcome, fact_minutes, created_at) VALUES(?,?,?,?,?,?)",
                     (order_code, None, None, "done" if is_pass else "rework", None, now))
        log_event(conn, actor_profile=actor, object_type="order", object_id=order_code, action="quality_check",
                  old_state=_json({"status": old_status, "attempt": attempt}),
                  new_state=_json({"status": new_status, "is_pass": bool(is_pass), "measured": mv, "deviation": deviation}),
                  result="ok", reason=note)
        resp = {"ok": True, "order_code": order_code, "attempt_no": attempt, "is_pass": bool(is_pass), "deviation": deviation, "new_status": new_status}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=order_code, actor=actor, action="quality_check",
                           body={"action":"record_quality","order_code":order_code,"actor":actor,"measured_value":measured_value,"unit":unit,"lower_bound":lower_bound,"upper_bound":upper_bound,"note":note,"base_version":base_version}, response=resp, status="ok")
        conn.commit(); return resp
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()


def send_to_rework(*, command_id: str | None, order_code: str, actor: str, base_version: int = 1, reason: str | None = None):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"send_to_rework","order_code":order_code,"actor":actor,"base_version":base_version,"reason":reason}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
        row = conn.execute("SELECT * FROM orders WHERE code=?", (order_code,)).fetchone()
        if not row:
            raise ServiceError("Заказ не найден.", code="not_found", status=404)
        o = _d(row)
        attempt = int(o.get("attempt_no") or 1)
        # create a rework order as a new attempt? Spec: "Повтор отправляйте в исходную очередь с тем же номером копии и новой попыткой"
        # We'll increment attempt and re-queue same order (simple model).
        old_status = o["status"]
        new_attempt = attempt + 1
        conn.execute("UPDATE orders SET status='queued', attempt_no=?, note=? WHERE code=?", (new_attempt, reason, order_code))
        conn.execute("UPDATE assignments SET is_active=0 WHERE order_code=? AND is_active=1", (order_code,))
        log_event(conn, actor_profile=actor, object_type="order", object_id=order_code, action="send_to_rework",
                  old_state=_json({"status": old_status, "attempt": attempt}),
                  new_state=_json({"status": "queued", "attempt": new_attempt}), result="ok", reason=reason)
        resp = {"ok": True, "order_code": order_code, "old_attempt": attempt, "new_attempt": new_attempt, "new_status": "queued"}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=order_code, actor=actor, action="send_to_rework",
                           body={"action":"send_to_rework","order_code":order_code,"actor":actor,"base_version":base_version,"reason":reason}, response=resp, status="ok")
        conn.commit(); return resp
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()


# ---- completion / F-02 ----

def complete_order(order_code: str, *, actor: str = "Лаборант", command_id: str | None = None, actual_minutes: int | None = None, version: str = "v1"):
    """F-02: close work, record actual duration, reschedule not-started if differs."""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"complete_order","order_code":order_code,"actual_minutes":actual_minutes,"version":version}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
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
                           body={"action":"complete_order","order_code":order_code,"actual_minutes":actual_minutes,"version":version}, response=resp, status="ok")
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
            conn.execute("DELETE FROM assignments WHERE order_code=?", (o["code"],))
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

# ---- extra helpers ----

def create_order(*, command_id: str | None, code: str, model: str, minutes: int, shift_code: str, actor: str = "Лаборант", queue_order: int | None = None, source_case_id: str | None = None, copy_no: int | None = None, attempt_no: int = 1, promised_minute: int | None = None):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"create_order","code":code,"model":model,"minutes":minutes,"shift_code":shift_code,"queue_order":queue_order,"source_case_id":source_case_id,"copy_no":copy_no,"attempt_no":attempt_no,"promised_minute":promised_minute}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
        if not code or not str(code).strip():
            raise ServiceError("Код заказа обязателен.", code="bad_request")
        code = str(code).strip()
        model = str(model).strip()
        if not model:
            raise ServiceError("Модель обязательна.", code="bad_request")
        if not isinstance(minutes, int) or minutes <= 0:
            raise ServiceError("Минуты должны быть положительным целым числом.", code="bad_request")
        if not conn.execute("SELECT 1 FROM shifts WHERE code=?", (shift_code,)).fetchone():
            raise ServiceError(f"Смена {shift_code} не найдена.", code="not_found", status=404)
        exists = conn.execute("SELECT * FROM orders WHERE code=?", (code,)).fetchone()
        if exists:
            exr = _d(exists)
            raise ServiceError(f"Заказ с кодом '{code}' уже существует (модель {exr['model']}, {exr['minutes']} мин).", code="conflict")
        if queue_order is None:
            queue_order = int(conn.execute("SELECT COALESCE(MAX(queue_order),0) as m FROM orders WHERE shift_code=?", (shift_code,)).fetchone()["m"]) + 1
        conn.execute(
            """INSERT INTO orders(code, model, minutes, queue_order, status, shift_code, source_case_id, copy_no, attempt_no, promised_minute, author_profile)
               VALUES(?,?,?,?, 'queued', ?,?,?,?,?,?)""",
            (code, model, int(minutes), int(queue_order), shift_code, source_case_id, copy_no, attempt_no, promised_minute, actor),
        )
        log_event(conn, actor_profile=actor, object_type="order", object_id=code, action="create_order",
                  old_state=None, new_state=_json({"model": model, "minutes": minutes, "shift_code": shift_code, "copy_no": copy_no, "attempt_no": attempt_no}), result="ok")
        resp = {"ok": True, "order_code": code, "status": "queued"}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=code, actor=actor, action="create_order",
                           body={"action":"create_order","code":code,"model":model,"minutes":minutes,"shift_code":shift_code,"queue_order":queue_order,"source_case_id":source_case_id,"copy_no":copy_no,"attempt_no":attempt_no,"promised_minute":promised_minute}, response=resp, status="ok")
        conn.commit(); return resp
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()


def create_orders_from_case(case_id: str, *, actor: str = "Лаборант", shift_code: str = "S1", command_id: str | None = None):
    """Create queued orders from an accepted print_request case (one per copy)."""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"create_orders_from_case","case_id":case_id,"shift_code":shift_code}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
        row = conn.execute("SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if not row:
            raise ServiceError("Дело не найдено.", code="not_found", status=404)
        case = _d(row)
        payload = json.loads(case["payload_json"])
        model = str(payload.get("model") or "Модель").strip()
        copies = int(payload.get("copies") or 1)
        minutes = int(payload.get("minutes_per_copy") or payload.get("minutes") or 0)
        promised = payload.get("promised_minute")
        if minutes <= 0 or copies <= 0:
            raise ServiceError("В деле должны быть положительные тираж и минуты на копию.", code="bad_request")
        created = []
        max_q = int(conn.execute("SELECT COALESCE(MAX(queue_order),0) as m FROM orders WHERE shift_code=?", (shift_code,)).fetchone()["m"])
        for i in range(1, copies + 1):
            code = f"{case_id}-{i}"
            exists = conn.execute("SELECT 1 FROM orders WHERE code=?", (code,)).fetchone()
            if exists:
                continue
            conn.execute(
                """INSERT INTO orders(code, model, minutes, queue_order, status, shift_code, source_case_id, copy_no, attempt_no, promised_minute, author_profile)
                   VALUES(?,?,?,?, 'queued', ?,?,?,1,?,?)""",
                (code, model, minutes, max_q + i, shift_code, case_id, i, promised, case.get("author_profile")),
            )
            log_event(conn, actor_profile=actor, object_type="order", object_id=code, action="create_from_case",
                      old_state=None, new_state=_json({"case_id": case_id, "copy_no": i, "minutes": minutes}), result="ok")
            created.append(code)
        resp = {"ok": True, "case_id": case_id, "created_orders": created, "count": len(created)}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=case_id, actor=actor, action="create_orders_from_case",
                           body=body, response=resp, status="ok")
        conn.commit(); return resp
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()


def quality_summary():
    conn = connect()
    try:
        rows = conn.execute("""
            SELECT o.model,
                   COUNT(*) as checks,
                   SUM(CASE WHEN q.is_pass=0 THEN 1 ELSE 0 END) as defects,
                   SUM(CASE WHEN q.is_pass=0 THEN o.minutes ELSE 0 END) as defect_minutes
            FROM quality_checks q
            JOIN orders o ON o.code = q.order_code
            GROUP BY o.model
            ORDER BY defect_minutes DESC, o.model
        """).fetchall()
        return [_d(r) for r in rows]
    finally:
        conn.close()


def list_releases(printer: str | None = None, only_unchecked: bool = False, shift_code: str | None = None, status: str | None = None, q: str | None = None):
    conn = connect()
    try:
        sql = """
        SELECT o.code, o.model, o.minutes, o.status, o.copy_no, o.attempt_no, o.source_case_id, o.shift_code,
               a.printer_code, a.start_min, a.end_min,
               (SELECT COUNT(*) FROM quality_checks q WHERE q.order_code=o.code) as checks_count,
               (SELECT q2.is_pass FROM quality_checks q2 WHERE q2.order_code=o.code ORDER BY q2.id DESC LIMIT 1) as last_pass
        FROM orders o
        LEFT JOIN assignments a ON a.order_code=o.code AND a.is_active=1
        WHERE 1=1
        """
        params = []
        if shift_code:
            sql += " AND o.shift_code=?"; params.append(shift_code)
        if status:
            sql += " AND o.status=?"; params.append(status)
        if printer:
            sql += " AND a.printer_code=?"; params.append(printer)
        if q:
            sql += " AND (o.code LIKE ? OR o.model LIKE ?)"; params.extend([f"%{q}%", f"%{q}%"])
        if only_unchecked:
            sql += " AND (SELECT COUNT(*) FROM quality_checks q WHERE q.order_code=o.code)=0"
        sql += " ORDER BY o.shift_code, a.printer_code, a.start_min, o.code"
        return [_d(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()

# ---- F-06 downtime ----

def add_downtime(*, shift_code: str, printer_code: str, from_min: int, to_min: int, reason: str = "", actor: str = "Начальник смены", command_id: str | None = None, apply_rebuild: bool = True, version: str = "v1"):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"add_downtime","shift_code":shift_code,"printer_code":printer_code,"from_min":from_min,"to_min":to_min,"reason":reason,"apply_rebuild":apply_rebuild,"version":version}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
        if printer_code not in ("A","B"):
            raise ServiceError("Принтер должен быть A или B.", code="bad_request")
        if not isinstance(from_min, int) or not isinstance(to_min, int) or from_min < 0 or to_min < 0:
            raise ServiceError("Границы простоя должны быть неотрицательными целыми минутами.", code="bad_request")
        if to_min < from_min:
            raise ServiceError("Конец простоя не может быть раньше начала.", code="bad_request")
        if not conn.execute("SELECT 1 FROM shifts WHERE code=?", (shift_code,)).fetchone():
            raise ServiceError("Смена не найдена.", code="not_found", status=404)
        conn.execute("INSERT INTO downtimes(printer_code, shift_code, from_min, to_min, reason) VALUES(?,?,?,?,?)",
                     (printer_code, shift_code, from_min, to_min, reason))
        log_event(conn, actor_profile=actor, object_type="printer", object_id=printer_code, action="add_downtime",
                  old_state=None, new_state=_json({"shift_code": shift_code, "from_min": from_min, "to_min": to_min, "reason": reason}),
                  result="ok", reason=reason)
        resp = {"ok": True, "shift_code": shift_code, "printer_code": printer_code, "from_min": from_min, "to_min": to_min}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=shift_code, actor=actor, action="add_downtime", body=body, response=resp, status="ok")
        conn.commit()
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()
    plan = rebuild_plan(shift_code, actor=actor, version=version, reason=f"downtime {printer_code} {from_min}-{to_min}") if apply_rebuild else None
    resp["plan"] = plan
    return resp


def list_downtimes(shift_code: str | None = None):
    conn = connect()
    try:
        sql = "SELECT * FROM downtimes WHERE 1=1"
        params = []
        if shift_code:
            sql += " AND shift_code=?"; params.append(shift_code)
        sql += " ORDER BY shift_code, printer_code, from_min, id"
        return [_d(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()

# ---- F-07 transfer tail ----

def transfer_tail(*, shift_code: str, next_shift_code: str, actor: str = "Начальник смены", command_id: str | None = None, version: str = "v1"):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"transfer_tail","shift_code":shift_code,"next_shift_code":next_shift_code,"version":version}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId: тот же код команды уже использован с другим телом.", "code": "command_conflict"}
        shift = conn.execute("SELECT * FROM shifts WHERE code=?", (shift_code,)).fetchone()
        next_shift = conn.execute("SELECT * FROM shifts WHERE code=?", (next_shift_code,)).fetchone()
        if not shift or not next_shift:
            raise ServiceError("Смена не найдена.", code="not_found", status=404)
        limit = int(shift["duration_min"])
        next_limit = int(next_shift["duration_min"])
        rows = conn.execute("""
            SELECT o.*, a.printer_code, a.start_min, a.end_min
            FROM orders o LEFT JOIN assignments a ON a.order_code=o.code AND a.is_active=1
            WHERE o.shift_code=? AND o.status IN ('queued','assigned','blocked')
            ORDER BY o.queue_order, o.code
        """, (shift_code,)).fetchall()
        moved = []
        blocked = []
        kept = []
        max_next_q = int(conn.execute("SELECT COALESCE(MAX(queue_order),0) m FROM orders WHERE shift_code=?", (next_shift_code,)).fetchone()["m"])
        for r in rows:
            o = _d(r)
            end_min = o.get("end_min")
            if end_min is None or int(end_min) <= limit:
                kept.append(o["code"])
                continue
            if int(o["minutes"]) > next_limit:
                conn.execute("UPDATE orders SET is_blocked=1, block_reason=?, status='blocked' WHERE code=?",
                             (f"Модель дольше полной смены ({o['minutes']} > {next_limit})", o["code"]))
                conn.execute("UPDATE assignments SET is_active=0 WHERE order_code=? AND is_active=1", (o["code"],))
                blocked.append({"order_code": o["code"], "reason": "longer_than_shift", "minutes": int(o["minutes"]), "shift_limit": next_limit})
                log_event(conn, actor_profile=actor, object_type="order", object_id=o["code"], action="block_transfer",
                          old_state=_json({"shift_code": shift_code, "status": o["status"]}),
                          new_state=_json({"shift_code": shift_code, "status": "blocked"}),
                          result="ok", reason="Модель дольше полной смены; не переносится бесконечно")
                continue
            max_next_q += 1
            old_shift = o["shift_code"]
            conn.execute("UPDATE orders SET shift_code=?, queue_order=?, status='queued', is_blocked=0, block_reason=NULL WHERE code=?",
                         (next_shift_code, max_next_q, o["code"]))
            conn.execute("UPDATE assignments SET is_active=0 WHERE order_code=? AND is_active=1", (o["code"],))
            moved.append({"order_code": o["code"], "from_shift": old_shift, "to_shift": next_shift_code, "end_min": int(end_min), "queue_order": max_next_q})
            log_event(conn, actor_profile=actor, object_type="order", object_id=o["code"], action="transfer_to_next_shift",
                      old_state=_json({"shift_code": old_shift, "end_min": int(end_min)}),
                      new_state=_json({"shift_code": next_shift_code, "queue_order": max_next_q}),
                      result="ok", reason=f"Перенос хвоста из {shift_code} в {next_shift_code}")
        log_event(conn, actor_profile=actor, object_type="shift", object_id=shift_code, action="transfer_tail",
                  old_state=None, new_state=_json({"moved": len(moved), "blocked": len(blocked), "kept": len(kept)}),
                  result="ok", reason=f"В {next_shift_code}")
        resp = {"ok": True, "shift_code": shift_code, "next_shift_code": next_shift_code, "moved": moved, "blocked": blocked, "kept_count": len(kept)}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=shift_code, actor=actor, action="transfer_tail", body=body, response=resp, status="ok")
        conn.commit()
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()
    plan_from = rebuild_plan(shift_code, actor=actor, version=version, reason=f"after transfer tail to {next_shift_code}")
    plan_to = rebuild_plan(next_shift_code, actor=actor, version=version, reason=f"after receiving tail from {shift_code}")
    resp["plan_from"] = plan_from
    resp["plan_to"] = plan_to
    return resp

# ---- F-09 report / saved filters ----

def query_report(filters: dict):
    shift_code = (filters or {}).get("shift_code") or None
    printer = (filters or {}).get("printer") or None
    status = (filters or {}).get("status") or None
    q = (filters or {}).get("q") or None
    only_unchecked = bool((filters or {}).get("only_unchecked"))
    rows = list_releases(printer=printer, only_unchecked=only_unchecked, shift_code=shift_code, status=status, q=q)
    conn = connect()
    try:
        shifts = {r["code"]: _d(r) for r in conn.execute("SELECT * FROM shifts").fetchall()}
    finally:
        conn.close()
    report_rows = []
    for r in rows:
        sh = shifts.get(r.get("shift_code"), {})
        shift_dur = int(sh.get("duration_min", 0)) if sh else 0
        end_min = r.get("end_min")
        delay = (int(end_min) - shift_dur) if (end_min is not None and shift_dur) else None
        if delay is not None and delay < 0:
            delay = 0
        report_rows.append({
            "shift_code": r.get("shift_code"),
            "printer_code": r.get("printer_code") or "",
            "order_code": r.get("code"),
            "model": r.get("model"),
            "copy_no": r.get("copy_no") if r.get("copy_no") is not None else "",
            "attempt_no": r.get("attempt_no") or 1,
            "status": r.get("status"),
            "start_min": r.get("start_min") if r.get("start_min") is not None else "",
            "end_min": end_min if end_min is not None else "",
            "minutes": r.get("minutes"),
            "delay_min": delay if delay is not None else "",
            "checks_count": r.get("checks_count", 0),
            "last_pass": "" if r.get("last_pass") is None else ("pass" if r.get("last_pass") else "fail"),
        })
    return {"filters": filters or {}, "rows": report_rows, "count": len(report_rows)}


def save_filter(*, code: str, client: str, payload: dict, actor: str = "Лаборант", command_id: str | None = None):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        body = {"action":"save_filter","code":code,"client":client,"payload":payload}
        if command_id:
            chk = _check_command_conflict(conn, command_id, body)
            if chk and chk.get("replay"):
                conn.rollback(); return chk["response"]
            if chk and chk.get("conflict"):
                conn.rollback(); return {"ok": False, "error": "Конфликт commandId.", "code": "command_conflict"}
        if not code or not str(code).strip():
            raise ServiceError("Код фильтра обязателен.", code="bad_request")
        code = str(code).strip()
        snap = query_report(payload)
        conn.execute("INSERT OR REPLACE INTO saved_filters(code, client, payload_json, snapshot_json, snapshot_version, created_at) VALUES(?,?,?,?,?,?)",
                     (code, client, _json(payload), _json(snap), 1, utc_now()))
        log_event(conn, actor_profile=actor, object_type="filter", object_id=code, action="save_filter",
                  old_state=None, new_state=_json({"client": client, "payload": payload, "rows": len(snap.get("rows", []))}), result="ok")
        resp = {"ok": True, "code": code, "client": client, "rows": len(snap.get("rows", [])), "snapshot_version": 1}
        if command_id:
            _store_command(conn, command_id=command_id, case_id=code, actor=actor, action="save_filter", body=body, response=resp, status="ok")
        conn.commit(); return resp
    except ServiceError as e:
        conn.rollback(); return {"ok": False, "error": e.message, "code": e.code}
    except Exception as e:
        conn.rollback(); return {"ok": False, "error": str(e), "code": "internal_error"}
    finally:
        conn.close()


def get_saved_filter(code: str):
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM saved_filters WHERE code=?", (code,)).fetchone()
        if not row:
            return None
        d = _d(row)
        d["payload"] = json.loads(d["payload_json"])
        d["snapshot"] = json.loads(d["snapshot_json"]) if d.get("snapshot_json") else None
        return d
    finally:
        conn.close()


def list_saved_filters(client: str | None = None):
    conn = connect()
    try:
        sql = "SELECT code, client, payload_json, created_at, snapshot_version FROM saved_filters WHERE 1=1"
        params = []
        if client:
            sql += " AND client=?"; params.append(client)
        sql += " ORDER BY created_at DESC"
        out = []
        for r in conn.execute(sql, params).fetchall():
            d = _d(r); d["payload"] = json.loads(d["payload_json"]); out.append(d)
        return out
    finally:
        conn.close()


def export_report_csv(*, filter_code: str | None = None, filters: dict | None = None, use_snapshot: bool = True, actor: str = "Начальник смены"):
    meta = {"filter_code": filter_code, "used_snapshot": False}
    if filter_code:
        saved = get_saved_filter(filter_code)
        if not saved:
            raise ServiceError("Сохранённый фильтр не найден.", code="not_found", status=404)
        meta["filters"] = saved.get("payload")
        meta["snapshot_version"] = saved.get("snapshot_version")
        if use_snapshot and saved.get("snapshot"):
            report = saved["snapshot"]
            meta["used_snapshot"] = True
        else:
            report = query_report(saved.get("payload") or {})
    else:
        report = query_report(filters or {})
        meta["filters"] = filters or {}
    headers = ["shift_code","printer_code","order_code","model","copy_no","attempt_no","status","start_min","end_min","minutes","delay_min","checks_count","last_pass"]
    header_line = ["Смена","Принтер","Код заказа","Модель","№ копии","Попытка","Статус","Начало (мин)","Конец (мин)","Длительность (мин)","Задержка (мин)","Проверок (шт)","Итог контроля"]
    out = io.StringIO()
    w = csv.writer(out, delimiter=';', lineterminator='\n')
    w.writerow(header_line)
    for r in report.get("rows", []):
        w.writerow([r.get(h, "") for h in headers])
    csv_text = out.getvalue()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        log_event(conn, actor_profile=actor, object_type="report", object_id=filter_code or "ad-hoc", action="export_report",
                  old_state=None, new_state=_json({"rows": len(report.get("rows", [])), "used_snapshot": meta["used_snapshot"]}),
                  result="ok", reason=None)
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "csv_text": csv_text, "row_count": len(report.get("rows", [])), "meta": meta}
