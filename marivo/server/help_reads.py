"""Bounded live Help pages for the project read service."""

from __future__ import annotations

import logging
import re

from marivo._help.model import MarivoHelpTargetError
from marivo._help.render import render_help_text
from marivo.server.wire import JsonObject, JsonValue

_HEADER = re.compile(r"\ATarget: (?P<target>[^\n]+)\nKind: (?P<kind>[^\n]+)\n")
_ROUTE = re.compile(r"""marivo\.help\((["'])([a-z_][a-z0-9_.]*)\1\)""")


def _page(target: str) -> JsonObject:
    try:
        text = render_help_text(target)[0]
    except MarivoHelpTargetError as error:
        return {
            "target": target,
            "status": error.outcome,
            "message": error.message,
            "candidates": list(error.candidates),
        }
    except Exception:
        logging.getLogger("uvicorn.error").exception("Help rendering failed for %s", target)
        return {
            "target": target,
            "status": "unavailable",
            "message": "Live Help could not render this target; inspect the service logs.",
            "candidates": [],
        }
    header = _HEADER.match(text)
    if header is None:
        raise RuntimeError(f"Help page lacks its Target and Kind header: {target!r}")
    routes = tuple(dict.fromkeys(match.group(2) for match in _ROUTE.finditer(text)))
    return {
        "target": target,
        "status": "found",
        "canonical_target": header["target"],
        "kind": header["kind"],
        "text": text,
        "routes": list(routes),
    }


def pages(targets: tuple[str, ...]) -> JsonObject:
    """Render each requested target independently, preserving request order."""
    items: list[JsonValue] = [_page(target) for target in targets]
    return {"items": items}
