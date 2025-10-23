"""Build Hydra command invocations from parsed request data."""

from __future__ import annotations

import copy
import json
import shlex
import re
from typing import Any, List, Sequence

from .models import HeaderList, HttpRequest, ParameterList, ParameterSet


def escape_for_hydra(value: str) -> str:
    """Escape special characters so Hydra parses the string correctly."""

    return value.replace("\\", "\\\\").replace(":", "\\:")


def escape_failure_indicator(value: str) -> str:
    """Escape additional characters that confuse Hydra's optional parser."""

    escaped = escape_for_hydra(value)
    return escaped.replace(" ", "\\ ")


def build_header_options(headers: HeaderList) -> List[str]:
    """Return ``H=`` segments for headers that must be preserved."""

    options: List[str] = []
    for name, value in headers:
        lower = name.lower()
        if lower in {"host", "content-length"}:
            continue
        options.append(f"H={name}: {value}")
    return options


_FAILURE_PREFIX_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*=")


def normalize_failure_indicator(indicator: str) -> str:
    """Ensure the failure indicator uses a Hydra-recognised ``X=value`` shape."""

    if _FAILURE_PREFIX_PATTERN.match(indicator):
        return indicator
    return f"F={indicator}"


def _serialize_form(parameters: ParameterList, user_index: int, pass_index: int) -> str:
    parts: List[str] = []
    for idx, param in enumerate(parameters):
        if idx == user_index:
            value = "^USER^"
        elif idx == pass_index:
            value = "^PASS^"
        else:
            value = param.value
        parts.append(f"{param.name}={value}")
    return "&".join(parts)


def _set_json_value(root: Any, path, value: Any) -> None:
    current = root
    for key in path[:-1]:
        current = current[key]
    last = path[-1]
    current[last] = value


def _serialize_json(parameter_set: ParameterSet, user_index: int, pass_index: int) -> str:
    if parameter_set.source is None:
        raise ValueError("JSON parameters require the original request body.")
    template = json.loads(parameter_set.source)
    working = copy.deepcopy(template)
    for idx, param in enumerate(parameter_set.parameters):
        if param.key_path is None:
            continue
        if idx == user_index:
            replacement = "^USER^"
        elif idx == pass_index:
            replacement = "^PASS^"
        else:
            replacement = param.raw_value
        _set_json_value(working, param.key_path, replacement)
    return json.dumps(working, ensure_ascii=False, separators=(",", ":"))


def build_parameter_string(parameter_set: ParameterSet, user_index: int, pass_index: int) -> str:
    """Return the parameter string for the Hydra form specification."""

    if parameter_set.style in {"form", "query"}:
        return _serialize_form(parameter_set.parameters, user_index, pass_index)
    if parameter_set.style == "json":
        return _serialize_json(parameter_set, user_index, pass_index)
    raise ValueError(
        "Automatic command generation is not available for this payload. Provide a manual template instead."
    )


def build_hydra_command(
    request: HttpRequest,
    https: bool,
    parameters: ParameterSet,
    username_index: int,
    password_index: int,
    mode: str,
    username_value: str | None,
    username_list: str | None,
    password_value: str | None,
    password_list: str | None,
    failure_message: str,
    custom_parameter_string: str | None = None,
    extra_options: Sequence[str] | None = None,
) -> str:
    """Construct the final hydra command string."""

    command_parts: List[str] = ["hydra"]

    failure_message = failure_message.strip()
    if not failure_message:
        raise ValueError("A non-empty failure message is required.")

    if mode == "password":
        if not username_value:
            raise ValueError("A username is required for password brute-force mode.")
        if not password_list:
            raise ValueError("A password wordlist path is required.")
        command_parts.extend(["-l", username_value, "-P", password_list])
    elif mode == "username":
        if not username_list:
            raise ValueError("A username wordlist path is required.")
        if not password_value:
            raise ValueError("A password value is required.")
        command_parts.extend(["-L", username_list, "-p", password_value])
    elif mode == "both":
        if not username_list or not password_list:
            raise ValueError("Username and password list paths are required for combined mode.")
        command_parts.extend(["-L", username_list, "-P", password_list])
    else:  # pragma: no cover - defensive programming
        raise ValueError(f"Unsupported mode: {mode}")

    if extra_options:
        command_parts.extend(extra_options)

    host = request.host
    port = request.port

    module = ("https" if https else "http") + ("-post-form" if request.method == "POST" else "-get-form")

    default_port = 443 if https else 80
    if port and port != default_port:
        command_parts.extend(["-s", str(port)])

    command_parts.append(host)
    command_parts.append(module)

    parameter_string = (
        custom_parameter_string
        if custom_parameter_string is not None
        else build_parameter_string(parameters, username_index, password_index)
    )

    if request.method == "GET" and "?" in request.path:
        path_component = request.path.split("?", 1)[0]
    else:
        path_component = request.path

    header_options = [escape_for_hydra(option) for option in build_header_options(request.headers)]

    # Hydra 9.5 expects optional components to follow ``X=value``. Preserve
    # explicit prefixes (e.g. ``S=``, ``R=``) but fall back to ``F=`` when the
    # user supplies a bare substring.
    failure_component = escape_failure_indicator(normalize_failure_indicator(failure_message))

    form_components: List[str] = [
        escape_for_hydra(path_component),
        escape_for_hydra(parameter_string),
        *header_options,
        failure_component,
    ]

    form_spec = ":".join(form_components)
    quoted_parts = [shlex.quote(part) for part in command_parts]
    form_spec_quoted = '"' + form_spec.replace("\"", "\\\"") + '"'
    quoted_parts.append(form_spec_quoted)

    return " ".join(quoted_parts)
