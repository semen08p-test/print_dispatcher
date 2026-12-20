import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import service

HOST = "127.0.0.1"
PORT = 8765

_state = {"last_error": None, "last_command": None}


def _read_json(handler: BaseHTTPRequestHandler):
    length = int(handler.headers.get("Content-Length", 0) or 0)
    raw = handler.rfile.read(length) if length > 0 else b"{}"
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception as e:
        raise ValueError(f"Некорректный JSON: {e}")


def _send(handler: BaseHTTPRequestHandler, status: int, payload):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(data)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _error(self, status, message, code="error", details=None):
        _state["last_error"] = {"message": message, "code": code}
        _send(self, status, {"ok": False, "error": message, "code": code, "details": details})

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/api/health":
                d = service.diagnostics()
                d["last_error_state"] = _state["last_error"]
                return _send(self, 200, d)

            if path == "/api/shifts":
                return _send(self, 200, {"ok": True, "items": service.list_shifts()})
            if path == "/api/printers":
                return _send(self, 200, {"ok": True, "items": service.list_printers()})

            if path == "/api/orders":
                items = service.list_orders(
                    shift_code=qs.get("shift", [None])[0],
                    status=qs.get("status", [None])[0],
                    printer=qs.get("printer", [None])[0],
                    q=qs.get("q", [None])[0],
                )
                return _send(self, 200, {"ok": True, "items": items, "count": len(items)})

            if path.startswith("/api/orders/"):
                code = path.split("/", 3)[3]
                item = service.get_order(code)
                if not item:
                    return self._error(404, "Заказ не найден.", "not_found")
                return _send(self, 200, {"ok": True, "item": item})

            if path == "/api/events":
                items = service.list_events(
                    object_type=qs.get("object_type", [None])[0],
                    object_id=qs.get("object_id", [None])[0],
                    limit=int(qs.get("limit", ["200"])[0]),
                )
                return _send(self, 200, {"ok": True, "items": items})

            if path == "/api/cases":
                items = service.list_cases(kind=qs.get("kind", [None])[0])
                return _send(self, 200, {"ok": True, "items": items})

            if path == "/api/quality/summary":
                return _send(self, 200, {"ok": True, "items": service.quality_summary()})

            if path == "/api/quality/releases":
                items = service.list_releases(
                    printer=qs.get("printer", [None])[0],
                    only_unchecked=qs.get("only_unchecked", ["0"])[0] in ("1", "true", "yes"),
                    shift_code=qs.get("shift", [None])[0],
                    status=qs.get("status", [None])[0],
                    q=qs.get("q", [None])[0],
                )
                return _send(self, 200, {"ok": True, "items": items, "count": len(items)})

            if path == "/api/downtimes":
                return _send(self, 200, {"ok": True, "items": service.list_downtimes(qs.get("shift", [None])[0])})

            if path == "/api/filters":
                return _send(self, 200, {"ok": True, "items": service.list_saved_filters(qs.get("client", [None])[0])})

            if path == "/api/report":
                filters = {
                    "shift_code": qs.get("shift", [None])[0],
                    "printer": qs.get("printer", [None])[0],
                    "status": qs.get("status", [None])[0],
                    "q": qs.get("q", [None])[0],
                    "only_unchecked": qs.get("only_unchecked", ["0"])[0] in ("1","true","yes"),
                }
                return _send(self, 200, {"ok": True, "report": service.query_report(filters)})

            if path == "/api/report/export":
                filter_code = qs.get("filter_code", [None])[0]
                use_snapshot = qs.get("use_snapshot", ["1"])[0] in ("1","true","yes")
                filters = {
                    "shift_code": qs.get("shift", [None])[0],
                    "printer": qs.get("printer", [None])[0],
                    "status": qs.get("status", [None])[0],
                    "q": qs.get("q", [None])[0],
                    "only_unchecked": qs.get("only_unchecked", ["0"])[0] in ("1","true","yes"),
                }
                res = service.export_report_csv(filter_code=filter_code, filters=filters, use_snapshot=use_snapshot, actor=qs.get("actor", ["Начальник смены"])[0])
                return _send(self, 200, res)

            if path.startswith("/api/cases/"):
                case_id = path.split("/", 3)[3]
                item = service.get_case(case_id)
                if not item:
                    return self._error(404, "Дело не найдено.", "not_found")
                return _send(self, 200, {"ok": True, "item": item})

            return self._error(404, "Маршрут не найден.", "not_found")
        except Exception as e:
            return self._error(500, str(e), "internal_error")

    def do_POST(self):
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            body = _read_json(self)
            _state["last_command"] = {"path": path, "command_id": body.get("command_id")}

            if path == "/api/plan/rebuild":
                res = service.rebuild_plan(
                    body.get("shift_code", "S1"),
                    actor=body.get("actor", "Лаборант"),
                    version=body.get("version", "v1"),
                    command_id=body.get("command_id"),
                    reason=body.get("reason", "manual rebuild"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/orders/start":
                res = service.start_order(body["order_code"], actor=body.get("actor", "Лаборант"), command_id=body.get("command_id"))
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/orders/cancel":
                res = service.cancel_order(
                    body["order_code"], actor=body.get("actor", "Лаборант"), command_id=body.get("command_id"),
                    rebuild=bool(body.get("rebuild", True)), version=body.get("version", "v1"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/orders/complete":
                res = service.complete_order(
                    body["order_code"],
                    actor=body.get("actor", "Лаборант"),
                    command_id=body.get("command_id"),
                    actual_minutes=body.get("actual_minutes"),
                    version=body.get("version", "v1"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/orders/import":
                res = service.import_orders_csv(
                    body.get("shift_code", "S1"),
                    body.get("csv_text", ""),
                    actor=body.get("actor", "Начальник смены"),
                    filename=body.get("filename", "upload.csv"),
                    command_id=body.get("command_id"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/orders/create":
                res = service.create_order(
                    command_id=body.get("command_id"),
                    code=body.get("code"),
                    model=body.get("model"),
                    minutes=int(body.get("minutes")),
                    shift_code=body.get("shift_code", "S1"),
                    actor=body.get("actor", "Лаборант"),
                    queue_order=body.get("queue_order"),
                    source_case_id=body.get("source_case_id"),
                    copy_no=body.get("copy_no"),
                    attempt_no=int(body.get("attempt_no", 1)),
                    promised_minute=body.get("promised_minute"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/cases/create_orders":
                res = service.create_orders_from_case(
                    body["case_id"], actor=body.get("actor", "Лаборант"), shift_code=body.get("shift_code", "S1"),
                    command_id=body.get("command_id"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/cases/create":
                res = service.create_case(
                    command_id=body.get("command_id"),
                    case_id=body.get("case_id"),
                    kind=body.get("kind", "print_request"),
                    author=body.get("author", "Автор модели"),
                    payload=body.get("payload", {}),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/cases/update":
                res = service.update_case(
                    command_id=body.get("command_id"),
                    case_id=body["case_id"],
                    expected_version=body.get("expected_version"),
                    author=body.get("author", "Автор модели"),
                    payload=body.get("payload", {}),
                    action=body.get("action", "update"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/cases/review":
                res = service.review_case(
                    command_id=body.get("command_id"),
                    case_id=body["case_id"],
                    expected_version=body.get("expected_version"),
                    actor=body.get("actor", "Лаборант"),
                    action=body["action"],
                    reason=body.get("reason"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/quality/record":
                res = service.record_quality(
                    command_id=body.get("command_id"),
                    order_code=body["order_code"],
                    actor=body.get("actor", "Контролёр изделий"),
                    measured_value=body.get("measured_value"),
                    unit=body.get("unit", "mm"),
                    lower_bound=body.get("lower_bound"),
                    upper_bound=body.get("upper_bound"),
                    note=body.get("note"),
                    base_version=body.get("base_version", 1),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/quality/rework":
                res = service.send_to_rework(
                    command_id=body.get("command_id"),
                    order_code=body["order_code"],
                    actor=body.get("actor", "Контролёр изделий"),
                    base_version=body.get("base_version", 1),
                    reason=body.get("reason"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/downtime/add":
                res = service.add_downtime(
                    shift_code=body.get("shift_code", "S1"),
                    printer_code=body.get("printer_code"),
                    from_min=int(body.get("from_min", 0)),
                    to_min=int(body.get("to_min", 0)),
                    reason=body.get("reason", ""),
                    actor=body.get("actor", "Начальник смены"),
                    command_id=body.get("command_id"),
                    apply_rebuild=bool(body.get("apply_rebuild", True)),
                    version=body.get("version", "v1"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/plan/transfer_tail":
                res = service.transfer_tail(
                    shift_code=body.get("shift_code", "S1"),
                    next_shift_code=body.get("next_shift_code", "S2"),
                    actor=body.get("actor", "Начальник смены"),
                    command_id=body.get("command_id"),
                    version=body.get("version", "v1"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/filters/save":
                res = service.save_filter(
                    code=body.get("code"),
                    client=body.get("client", "C"),
                    payload=body.get("payload", {}),
                    actor=body.get("actor", "Лаборант"),
                    command_id=body.get("command_id"),
                )
                return _send(self, 200 if res.get("ok") else 400, res)

            if path == "/api/debug/fail_once":
                res = service.arm_fail_once(body.get("name"))
                return _send(self, 200, res)

            return self._error(404, "Маршрут не найден.", "not_found")
        except KeyError as e:
            return self._error(400, f"Не хватает поля: {e}", "bad_request")
        except ValueError as e:
            return self._error(400, str(e), "bad_json")
        except Exception as e:
            return self._error(500, str(e), "internal_error")


def run():
    service.init()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Print Dispatch API running at http://{HOST}:{PORT}")
    print(f"DB: {service.DB_PATH}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    run()
