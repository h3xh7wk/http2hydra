"""Utilities for reading and parsing raw HTTP requests."""

from __future__ import annotations

import json
from typing import Any, List, Sequence, Tuple

from .models import HttpRequest, Parameter, ParameterSet, RequestParseError


def read_request_file(path: str) -> str:
    """Read the HTTP request from *path* and return its content."""

    try:
        with open(path, "r", encoding="utf-8") as file:
            return file.read()
    except FileNotFoundError as exc:  # pragma: no cover - simple passthrough
        raise RequestParseError(f"Request file not found: {path}") from exc
    except OSError as exc:  # pragma: no cover - simple passthrough
        raise RequestParseError(f"Unable to read request file: {path}") from exc


def split_head_body(raw_request: str) -> Tuple[str, str]:
    """Split the raw request into headers and body, handling CRLF variations."""

    if "\r\n\r\n" in raw_request:
        return raw_request.split("\r\n\r\n", 1)
    if "\n\n" in raw_request:
        return raw_request.split("\n\n", 1)
    return raw_request, ""


def parse_headers(lines: Sequence[str]) -> List[Tuple[str, str]]:
    """Parse header lines into a ``(name, value)`` list."""

    headers: List[Tuple[str, str]] = []
    for line in lines:
        if not line.strip():
            continue
        if ":" not in line:
            raise RequestParseError(f"Malformed header line: {line!r}")
        name, value = line.split(":", 1)
        headers.append((name.strip(), value.lstrip()))
    return headers


def parse_host(header_value: str) -> Tuple[str, int | None]:
    """Extract host and optional port from the Host header value."""

    value = header_value.strip()
    if not value:
        raise RequestParseError("Host header is empty.")

    if value.startswith("[") and "]" in value:
        end_index = value.index("]")
        host = value[: end_index + 1]
        remainder = value[end_index + 1 :]
        if remainder.startswith(":"):
            port_str = remainder[1:]
            port = int(port_str)
        else:
            port = None
        return host, port

    if value.count(":") == 0:
        return value, None

    host, port_str = value.rsplit(":", 1)
    if port_str.isdigit():
        return host, int(port_str)
    return value, None


def parse_http_request(content: str) -> HttpRequest:
    """Parse raw request *content* into an :class:`HttpRequest`."""

    header_part, body = split_head_body(content)
    header_lines = header_part.replace("\r", "").split("\n")
    header_lines = [line for line in header_lines if line]
    if not header_lines:
        raise RequestParseError("The request file does not contain a request line.")

    request_line = header_lines[0]
    parts = request_line.split()
    if len(parts) != 3:
        raise RequestParseError(f"Malformed request line: {request_line!r}")
    method, path, version = parts

    headers = parse_headers(header_lines[1:])
    header_dict = {name.lower(): value for name, value in headers}
    if "host" not in header_dict:
        raise RequestParseError("Host header is required in the request.")

    host, port = parse_host(header_dict["host"])

    return HttpRequest(
        method=method.upper(),
        path=path,
        version=version,
        headers=headers,
        body=body,
        host=host,
        port=port,
    )


def parse_parameters(param_string: str) -> List[Parameter]:
    """Convert a URL-style parameter string into ``Parameter`` objects."""

    parameters: List[Parameter] = []
    if not param_string:
        return parameters
    for raw_pair in param_string.split("&"):
        if "=" in raw_pair:
            name, value = raw_pair.split("=", 1)
        else:
            name, value = raw_pair, ""
        parameters.append(Parameter(name=name, value=value, raw_value=value))
    return parameters


def _format_path(path: Tuple[Any, ...]) -> str:
    label = ""
    for part in path:
        if isinstance(part, int):
            label += f"[{part}]"
        else:
            label += ("." if label else "") + str(part)
    return label or "<root>"


def _flatten_json(value: Any, path: Tuple[Any, ...] = ()) -> List[Parameter]:
    parameters: List[Parameter] = []
    if isinstance(value, dict):
        for key, item in value.items():
            parameters.extend(_flatten_json(item, path + (key,)))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            parameters.extend(_flatten_json(item, path + (index,)))
    else:
        formatted = value
        if isinstance(value, str):
            display = value
        else:
            display = json.dumps(value, ensure_ascii=False)
        parameters.append(
            Parameter(
                name=_format_path(path),
                value=display,
                raw_value=formatted,
                key_path=path,
            )
        )
    return parameters


def parse_json_parameters(body: str) -> ParameterSet:
    """Parse a JSON body and expose scalar values as parameters."""

    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RequestParseError(f"Invalid JSON payload: {exc}") from exc

    parameters = _flatten_json(data)
    return ParameterSet(parameters=parameters, style="json", source=body)


def gather_parameters(request: HttpRequest) -> ParameterSet:
    """Extract parameters from the request path or body."""

    if request.method == "GET":
        query = ""
        if "?" in request.path:
            query = request.path.split("?", 1)[1]
        return ParameterSet(parameters=parse_parameters(query), style="query", source=query)

    if request.method == "POST":
        content_type = request.header_dict.get("content-type", "").split(";")[0].strip().lower()
        body = request.body.strip()
        if content_type == "application/x-www-form-urlencoded":
            return ParameterSet(parameters=parse_parameters(body), style="form", source=body)
        if content_type == "application/json" or body.startswith("{") or body.startswith("["):
            try:
                return parse_json_parameters(body)
            except RequestParseError:
                pass
        return ParameterSet(parameters=[], style="raw", source=body)

    raise RequestParseError(f"Unsupported HTTP method: {request.method}")
