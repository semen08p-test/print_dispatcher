import json
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

DEFAULT_BASE = "http://127.0.0.1:8765"


class ApiError(Exception):
    def __init__(self, message, code=None, payload=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.payload = payload or {}


def _request(method: str, path: str, payload=None, base: str = DEFAULT_BASE, timeout: float = 5.0):
    url = base.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"ok": False, "error": raw or str(e), "code": "http_error"}
        msg = payload.get("error") or str(e)
        raise ApiError(msg, payload.get("code"), payload)
    except URLError as e:
        raise ApiError(f"Сервис недоступен: {e.reason}", "connection_error")
    except Exception as e:
        raise ApiError(str(e), "client_error")


def get(path, base=DEFAULT_BASE, timeout=5.0):
    return _request("GET", path, None, base, timeout)


def post(path, payload, base=DEFAULT_BASE, timeout=5.0):
    return _request("POST", path, payload, base, timeout)
