"""Small structured-audit helpers that never log questions or error details."""
import json
import re
from contextvars import ContextVar
from uuid import uuid4

REQUEST_ID = ContextVar("datasentinel_request_id", default=None)
SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def request_id(candidate=None):
    candidate = str(candidate or "")
    return candidate if SAFE_REQUEST_ID.fullmatch(candidate) else uuid4().hex


def current_request_id():
    return REQUEST_ID.get()


def log_event(logger, event, **fields):
    payload = {"message": event, "event": event, "request_id": current_request_id(), **fields}
    logger.info(json.dumps(payload, default=str, separators=(",", ":")))
