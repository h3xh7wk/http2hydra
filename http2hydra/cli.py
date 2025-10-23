"""Command-line interface for converting HTTP requests into Hydra commands."""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from ._meta import APP_AUTHOR, APP_NAME, __version__
from .command_builder import build_hydra_command
from .models import Parameter, ParameterSet, RequestParseError
from .parsers import gather_parameters, parse_http_request, read_request_file
from .prompts import (
    StepBackRequested,
    prompt_boolean,
    prompt_choice,
    prompt_index,
    prompt_menu_index,
    prompt_optional_int,
    prompt_text,
    supports_interactive,
)
from .wordlists import discover_wordlists, pick_preferred_wordlist

USERNAME_HINTS = ("user", "login", "email", "account")
PASSWORD_HINTS = ("pass", "pwd", "secret")

ADVANCED_OPTION_FIELDS = (
    "tasks",
    "total_tasks",
    "wait_time",
    "retry_wait",
    "exit_on_success",
    "restore_session",
    "ignore_restore",
    "ssl_connect",
    "loop_users",
    "try_null_password",
    "try_login_as_pass",
    "try_reversed_login",
    "quiet",
)


def _friendly_path(path: Path) -> str:
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def detect_https(port: int | None, header_lookup, override: Optional[bool]) -> bool:
    """Heuristic detection for HTTPS with a simple confirmation prompt."""

    if override is not None:
        return override

    forwarded_proto = header_lookup.get("x-forwarded-proto", "").strip().lower()
    front_end_https = header_lookup.get("front-end-https", "").strip().lower()

    if port == 443 or forwarded_proto == "https" or front_end_https in {"on", "https"}:
        return True

    default_https = True if port == 443 else False
    return prompt_boolean("Is the target using HTTPS?", default=default_https)


def display_parameters(parameters: Sequence[Parameter], username_guess: int | None, password_guess: int | None) -> None:
    """Render detected parameters in a friendly format."""

    if not parameters:
        print(
            "No parameters were detected automatically. Provide a payload template using --template or",
            "--template-file so the placeholders (^USER^/^PASS^) can be inserted.",
            file=sys.stderr,
        )
        return

    print("\nDetected parameters:")
    for idx, param in enumerate(parameters, start=1):
        badges = []
        if username_guess is not None and idx - 1 == username_guess:
            badges.append("username?")
        if password_guess is not None and idx - 1 == password_guess:
            badges.append("password?")
        badge_text = f" [{', '.join(badges)}]" if badges else ""
        print(f"  {idx}. {param.name}{badge_text} = {param.pretty()}")


def _resolve_field_spec(
    spec: Optional[str],
    parameters: Sequence[Parameter],
    field: str,
) -> Optional[int]:
    if spec is None:
        return None
    candidate = spec.strip()
    if not candidate:
        return None
    if candidate.isdigit():
        index = int(candidate) - 1
        if 0 <= index < len(parameters):
            return index
        raise RequestParseError(f"{field} index {candidate} is out of range.")

    lower_candidate = candidate.lower()
    for idx, param in enumerate(parameters):
        if param.name.lower() == lower_candidate:
            return idx
    for idx, param in enumerate(parameters):
        if lower_candidate in param.name.lower():
            return idx
    raise RequestParseError(f"Unable to match {field} field name '{spec}'.")


def _guess_field(parameters: Sequence[Parameter], hints: Sequence[str]) -> Optional[int]:
    for idx, param in enumerate(parameters):
        lower = param.name.lower()
        if any(hint in lower for hint in hints):
            return idx
    return None


def select_fields(
    parameters: Sequence[Parameter],
    username_spec: Optional[str],
    password_spec: Optional[str],
    non_interactive: bool,
) -> tuple[int, int]:
    """Select the username and password parameters."""

    if len(parameters) < 2:
        raise RequestParseError(
            "At least two parameters are required to identify username and password fields. "
            "Provide --template/--template-file for payloads without discrete parameters."
        )

    username_guess = _guess_field(parameters, USERNAME_HINTS)
    password_guess = _guess_field(parameters, PASSWORD_HINTS)

    display_parameters(parameters, username_guess, password_guess)

    parameter_labels = [
        f"{idx + 1}. {param.name} = {param.pretty()}"
        for idx, param in enumerate(parameters)
    ]

    username_index = _resolve_field_spec(username_spec, parameters, "Username") or username_guess
    password_index = _resolve_field_spec(password_spec, parameters, "Password") or password_guess

    if non_interactive:
        if username_index is None or password_index is None:
            raise RequestParseError(
                "Username and password fields must be provided in non-interactive mode."
            )
        if username_index == password_index:
            raise RequestParseError("Username and password fields must be different.")
        return username_index, password_index

    while True:
        if username_index is None:
            try:
                username_index = prompt_index(
                    "Select the username field", len(parameters), labels=parameter_labels
                )
            except StepBackRequested:
                raise
        if password_index is None or password_index == username_index:
            while True:
                try:
                    password_index = prompt_index(
                        "Select the password field",
                        len(parameters),
                        exclude=username_index,
                        labels=parameter_labels,
                    )
                except StepBackRequested:
                    username_index = None
                    password_index = None
                    break
                if password_index == username_index:
                    print("Username and password cannot be the same field.")
                    continue
                break
            if username_index is None:
                continue
        if password_index is not None and password_index != username_index:
            return username_index, password_index
        print("Username and password cannot be the same field.")
        password_index = None


def choose_mode(
    mode_override: Optional[str],
    non_interactive: bool,
    previous_mode: Optional[str] = None,
) -> str:
    """Prompt for the brute-force mode."""

    if mode_override:
        return mode_override

    if non_interactive:
        raise RequestParseError("--mode is required when running with --non-interactive.")

    options = [
        "1) Username enumeration (fixed password)",
        "2) Password brute-force (known username)",
        "3) Both username and password lists",
    ]
    for option in options:
        print(f"  {option}")
    mapping = ["username", "password", "both"]
    default_index = mapping.index(previous_mode) if previous_mode in mapping else 2
    selection = prompt_menu_index("Select brute-force mode", options, default_index=default_index)
    return mapping[selection if selection is not None else default_index]


def _recommended_next_component(
    current_path: Path, recommended_parts: Sequence[str]
) -> Optional[str]:
    if not recommended_parts:
        return None
    current_parts = current_path.parts
    if len(current_parts) >= len(recommended_parts):
        return None
    if current_parts != recommended_parts[: len(current_parts)]:
        return None
    return recommended_parts[len(current_parts)]


def _browse_wordlist(kind: str, recommended: Optional[Path]) -> str:
    current_path = Path("/")
    recommended_parts: Sequence[str] = recommended.parts if recommended else ()

    if recommended:
        print(
            f"\nPreferred {kind} wordlist detected at {_friendly_path(recommended)}. "
            "Navigate with the arrows to select it or choose a different file.",
        )

    while True:
        try:
            children = list(current_path.iterdir())
            unreadable = False
        except (PermissionError, OSError):
            children = []
            unreadable = True

        sorted_children: list[tuple[Path, bool]] = []
        for child in children:
            try:
                is_dir = child.is_dir()
            except OSError:
                is_dir = False
            sorted_children.append((child, is_dir))
        sorted_children.sort(key=lambda item: (0 if item[1] else 1, item[0].name.lower()))

        labels: list[str] = []
        targets: list[Optional[Path]] = []

        if current_path.parent != current_path:
            labels.append(".. (go up)")
            targets.append(current_path.parent)

        for child, is_dir in sorted_children:
            name = child.name or child.anchor
            label = f"{name}/" if is_dir else name
            labels.append(label)
            targets.append(child)

        labels.append("Enter custom path")
        targets.append(None)

        default_index = 0
        next_component = _recommended_next_component(current_path, recommended_parts)
        if next_component is not None:
            for idx, target in enumerate(targets):
                if target is None:
                    continue
                if (
                    labels[idx].startswith("..")
                    and target == current_path.parent
                    and current_path.parent != current_path
                ):
                    continue
                candidate_name = target.name or target.anchor
                if candidate_name == next_component:
                    default_index = idx
                    break

        if not supports_interactive():
            print(f"\nCurrent {kind} directory: {current_path}")
            if unreadable and len(labels) == 1:
                print("  [permission denied]")
            for idx, label in enumerate(labels, start=1):
                print(f"  {idx}. {label}")

        prompt_label = f"Select {kind} wordlist — {current_path}"
        if unreadable and len(labels) == 1:
            prompt_label += " (permission denied)"

        selection = prompt_menu_index(
            prompt_label,
            labels,
            default_index=default_index if labels else None,
        )

        chosen = targets[selection if selection is not None else 0]
        if chosen is None:
            return prompt_text(f"Path to {kind} wordlist", required=True)

        if labels[selection if selection is not None else 0].startswith(".."):
            current_path = chosen
            continue

        try:
            if chosen.is_dir():
                current_path = chosen
                continue
        except OSError:
            pass

        return str(chosen)


def _prompt_wordlist_menu(kind: str, options: Sequence[Path], default_index: int) -> str:
    labels = [
        f"{idx + 1}. {_friendly_path(candidate)}{' (default)' if idx == default_index else ''}"
        for idx, candidate in enumerate(options)
    ]
    print(f"\nAvailable {kind} wordlists:")
    for label in labels:
        print(f"  {label}")
    print("  0. Custom value")
    selection = prompt_menu_index(
        f"Select {kind} wordlist (choose 'Custom value' for another path)",
        labels,
        default_index=default_index,
        allow_custom=True,
    )
    if selection is None:
        return prompt_text(f"Path to {kind} wordlist", required=True)
    return str(options[selection])


def resolve_wordlist(
    kind: str,
    existing_value: Optional[str],
    options: Sequence[Path],
    non_interactive: bool,
) -> str:
    if existing_value:
        return existing_value
    if non_interactive:
        raise RequestParseError(f"--{kind}-list is required in non-interactive mode.")
    preferred = pick_preferred_wordlist(options)
    if supports_interactive():
        return _browse_wordlist(kind, preferred)

    if not options:
        return prompt_text(f"Path to {kind} wordlist", required=True)

    default_index = options.index(preferred) if preferred else 0
    default_path = options[default_index]

    print(
        f"\nDetected {kind} wordlists (default {_friendly_path(default_path)}).",
    )
    return _prompt_wordlist_menu(kind, options, default_index)


def build_cli_parser() -> argparse.ArgumentParser:
    """Create the top-level argument parser."""

    parser = argparse.ArgumentParser(
        prog=APP_NAME,
        description=(
            f"{APP_NAME} v{__version__} — convert captured HTTP requests into "
            f"Hydra command lines (crafted by {APP_AUTHOR})."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "-r",
        "--request",
        required=True,
        help="Path to the file containing the raw HTTP request",
    )
    parser.add_argument(
        "--mode",
        choices=["username", "password", "both"],
        help="Hydra brute-force mode to use",
    )
    parser.add_argument(
        "--username-field",
        help="Username parameter (name or 1-based index) to preselect",
    )
    parser.add_argument(
        "--password-field",
        help="Password parameter (name or 1-based index) to preselect",
    )
    parser.add_argument("--username", help="Username to test for password brute-force mode")
    parser.add_argument("--username-list", help="Path to a username wordlist")
    parser.add_argument("--password", dest="password_value", help="Password to use for username enumeration")
    parser.add_argument("--password-list", help="Path to a password wordlist")
    parser.add_argument(
        "--failure-message",
        help="Failure indicator substring (prefix with F=/S=/R= for advanced Hydra options)",
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Do not prompt for missing input; fail instead",
    )
    parser.add_argument("--tasks", type=int, help="Parallel tasks for the target (-t)")
    parser.add_argument("--total-tasks", type=int, help="Overall parallel tasks for host lists (-T)")
    parser.add_argument("--wait-time", type=int, help="Response timeout in seconds (-w)")
    parser.add_argument("--retry-wait", type=int, help="Delay between connects per thread (-W)")
    parser.add_argument(
        "--exit-on-success",
        choices=["none", "per-host", "global"],
        help="Stop after the first success (per-host uses -f, global uses -F)",
    )
    parser.add_argument(
        "--verbosity",
        choices=["normal", "verbose", "progress", "debug"],
        help="Hydra verbosity level",
    )
    template_group = parser.add_mutually_exclusive_group()
    template_group.add_argument(
        "--template",
        help="Manual payload template containing ^USER^ and ^PASS^ placeholders",
    )
    template_group.add_argument(
        "--template-file",
        help="Path to a file containing a manual payload template",
    )
    parser.add_argument(
        "--output",
        help="Write the generated Hydra command to this file instead of stdout",
    )
    parser.add_argument(
        "--show-summary",
        action="store_true",
        help="Display a parsed request summary before prompting",
    )
    parser.add_argument(
        "--help-menu",
        action="store_true",
        help="Show a guided help menu describing common workflows and exit",
    )
    https_group = parser.add_mutually_exclusive_group()
    https_group.add_argument("--https", dest="https_override", action="store_const", const=True, help="Force HTTPS")
    https_group.add_argument("--http", dest="https_override", action="store_const", const=False, help="Force HTTP")
    parser.add_argument(
        "--restore-session",
        dest="restore_session",
        action="store_true",
        help="Resume from an existing hydra.restore checkpoint (-R)",
    )
    parser.add_argument(
        "--no-restore-session",
        dest="restore_session",
        action="store_false",
        help="Do not resume previous sessions",
    )
    parser.add_argument(
        "--ignore-restore",
        dest="ignore_restore",
        action="store_true",
        help="Ignore existing restore files (-I)",
    )
    parser.add_argument(
        "--no-ignore-restore",
        dest="ignore_restore",
        action="store_false",
        help="Honor existing restore files (default)",
    )
    parser.add_argument(
        "--ssl-connect",
        dest="ssl_connect",
        action="store_true",
        help="Force SSL/TLS negotiation via -S",
    )
    parser.add_argument(
        "--no-ssl-connect",
        dest="ssl_connect",
        action="store_false",
        help="Do not force SSL/TLS negotiation",
    )
    parser.add_argument(
        "--loop-users",
        dest="loop_users",
        action="store_true",
        help="Loop through usernames first (-u)",
    )
    parser.add_argument(
        "--no-loop-users",
        dest="loop_users",
        action="store_false",
        help="Use Hydra's default looping order",
    )
    parser.add_argument(
        "--try-null-password",
        dest="try_null_password",
        action="store_true",
        help="Include empty password attempts (-e n)",
    )
    parser.add_argument(
        "--no-try-null-password",
        dest="try_null_password",
        action="store_false",
        help="Skip empty password attempts",
    )
    parser.add_argument(
        "--try-login-as-pass",
        dest="try_login_as_pass",
        action="store_true",
        help="Reuse the username as the password (-e s)",
    )
    parser.add_argument(
        "--no-try-login-as-pass",
        dest="try_login_as_pass",
        action="store_false",
        help="Skip username-as-password attempts",
    )
    parser.add_argument(
        "--try-reversed-login",
        dest="try_reversed_login",
        action="store_true",
        help="Try the reversed username as password (-e r)",
    )
    parser.add_argument(
        "--no-try-reversed-login",
        dest="try_reversed_login",
        action="store_false",
        help="Skip reversed username attempts",
    )
    parser.add_argument(
        "--quiet",
        dest="quiet",
        action="store_true",
        help="Silence connection error output (-q)",
    )
    parser.add_argument(
        "--no-quiet",
        dest="quiet",
        action="store_false",
        help="Show connection error output (default)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{APP_NAME} {__version__} (made by {APP_AUTHOR})",
    )
    parser.epilog = (
        "Made by h3xh7wk • Version 1.0\n"
        "Tip: use --template when working with JSON or other payloads that are not automatically "
        "form-encoded."
    )
    parser.set_defaults(
        restore_session=None,
        ignore_restore=None,
        ssl_connect=None,
        loop_users=None,
        try_null_password=None,
        try_login_as_pass=None,
        try_reversed_login=None,
        quiet=None,
    )
    return parser


def _load_template_from_args(template: Optional[str], template_file: Optional[str]) -> Optional[str]:
    if template is not None:
        return template
    if template_file:
        if not os.path.exists(template_file):
            raise RequestParseError(f"Template file not found: {template_file}")
        with open(template_file, "r", encoding="utf-8") as handle:
            return handle.read()
    return None


def print_help_menu() -> None:
    print(
        f"http2hydra v{__version__} quick guide — built by {APP_AUTHOR}\n"
        "  1. Capture a raw request (for example with Burp or mitmproxy) and save it.\n"
        "  2. Run `http2hydra -r request.txt` and follow the guided prompts.\n"
        "  3. Mark the username and password parameters, then pick the attack mode.\n"
        "  4. Browse to preferred wordlists (rockyou.txt is suggested when present).\n"
        "  5. Opt into advanced options to control threads, retries, SSL, and smart rules.\n"
        "  6. Copy the single generated Hydra command and execute it against your target."
    )


def print_summary(request, parameter_set: ParameterSet) -> None:
    print("\nRequest summary:")
    print(f"  Method: {request.method}")
    print(f"  Path:   {request.path}")
    print(f"  Host:   {request.host}{':' + str(request.port) if request.port else ''}")
    print(f"  Params: {len(parameter_set.parameters)} detected ({parameter_set.style})")


VERBOSITY_FLAGS = {
    "normal": None,
    "verbose": "-v",
    "progress": "-V",
    "debug": "-d",
}


@dataclass
class InteractiveResult:
    https: bool
    template_override: Optional[str]
    username_index: int
    password_index: int
    mode: str
    username_value: Optional[str]
    username_list: Optional[str]
    password_value: Optional[str]
    password_list: Optional[str]
    failure_message: str
    extra_options: list[str]


def collect_additional_options(
    args,
    non_interactive: bool,
    advanced_requested_override: Optional[bool] = None,
    previous_verbosity: Optional[str] = None,
) -> tuple[list[str], Optional[str]]:
    """Gather extra Hydra switches based on CLI arguments or interactive prompts."""

    options: list[str] = []

    any_overrides = any(getattr(args, field, None) is not None for field in ADVANCED_OPTION_FIELDS)

    advanced_requested = False
    if non_interactive:
        advanced_requested = False
    elif advanced_requested_override is not None:
        advanced_requested = advanced_requested_override
    else:
        question = (
            "Configure advanced Hydra options (threads, waits, smart password tries)?"
            if not any_overrides
            else "Review or adjust advanced Hydra options supplied on the command line?"
        )
        default_choice = True if any_overrides else False
        advanced_requested = prompt_boolean(question, default=default_choice)

    verbosity_choice = args.verbosity
    if verbosity_choice is None:
        verbosity_choice = previous_verbosity
    if verbosity_choice is None:
        if non_interactive:
            verbosity_choice = "normal"
        else:
            print("\nVerbosity levels:")
            print("  normal   - standard Hydra output")
            print("  verbose  - include connection status updates (-v)")
            print("  progress - show each login attempt (-V)")
            print("  debug    - extremely verbose debug output (-d)")
            verbosity_choice = prompt_choice(
                "Select Hydra verbosity",
                ["normal", "verbose", "progress", "debug"],
                default=previous_verbosity or "normal",
            )
    verbosity_flag = VERBOSITY_FLAGS.get(verbosity_choice or "normal")
    if verbosity_flag:
        options.append(verbosity_flag)

    def maybe_prompt_int(attr: str, question: str, flag: str, display_default: Optional[int] = None, minimum: int = 1) -> None:
        value = getattr(args, attr)
        if value is None and advanced_requested and not non_interactive:
            value = prompt_optional_int(question, display_default=display_default, minimum=minimum)
        if value is not None:
            options.extend([flag, str(value)])

    def maybe_prompt_flag(attr: str, question: str, flag: str, default: Optional[bool] = False) -> None:
        value = getattr(args, attr)
        if value is None and advanced_requested and not non_interactive:
            value = prompt_boolean(question, default=default)
        if value:
            options.append(flag)

    if advanced_requested and not non_interactive:
        print("\nAdvanced Hydra tuning:")

    maybe_prompt_int("tasks", "Parallel tasks (-t) [Hydra default 16]", "-t")
    maybe_prompt_int(
        "total_tasks",
        "Overall parallel tasks for target lists (-T) [Hydra default 64]",
        "-T",
    )
    maybe_prompt_int(
        "wait_time",
        "Response timeout in seconds (-w) [Hydra default 32]",
        "-w",
        minimum=0,
    )
    maybe_prompt_int(
        "retry_wait",
        "Delay between connects per thread (-W) [Hydra default 0]",
        "-W",
        display_default=0,
        minimum=0,
    )

    exit_choice = getattr(args, "exit_on_success", None)
    if exit_choice is None and advanced_requested and not non_interactive:
        print("Stop after success options:")
        print("  none     - continue trying other combos")
        print("  per-host - stop per target host once a pair is found (-f)")
        print("  global   - stop entirely after the first success (-F)")
        exit_choice = prompt_choice("Exit behaviour", ["none", "per-host", "global"], default="none")
    if exit_choice == "per-host":
        options.append("-f")
    elif exit_choice == "global":
        options.append("-F")

    maybe_prompt_flag("restore_session", "Resume previous hydra.restore session?", "-R")
    maybe_prompt_flag("ignore_restore", "Ignore existing hydra.restore files?", "-I")
    maybe_prompt_flag("ssl_connect", "Force SSL/TLS negotiation with -S?", "-S")
    maybe_prompt_flag("loop_users", "Loop through usernames first (-u)?", "-u")
    maybe_prompt_flag("quiet", "Silence connection error output (-q)?", "-q")

    e_flags: list[str] = []

    def maybe_prompt_e(attr: str, question: str, flag_char: str) -> None:
        value = getattr(args, attr)
        if value is None and advanced_requested and not non_interactive:
            value = prompt_boolean(question, default=False)
        if value:
            e_flags.append(flag_char)

    maybe_prompt_e("try_null_password", "Try empty passwords (-e n)?", "n")
    maybe_prompt_e("try_login_as_pass", "Try username as password (-e s)?", "s")
    maybe_prompt_e("try_reversed_login", "Try reversed username (-e r)?", "r")

    if e_flags:
        options.extend(["-e", "".join(e_flags)])

    return options, verbosity_choice


def run_interactive_session(
    args,
    request,
    parameters: ParameterSet,
    template_override: Optional[str],
    discovered_wordlists: Sequence[Path],
) -> InteractiveResult:
    """Drive the interactive workflow with step-back support."""

    advanced_requested = False
    advanced_prompt_shown = False
    https_result = False

    template_value = template_override
    template_warned = False
    last_template_value = template_override

    username_index: Optional[int] = None
    password_index: Optional[int] = None
    mode_choice = args.mode

    username_value = args.username
    username_list = args.username_list
    password_value = args.password_value
    password_list = args.password_list

    failure_message_value: Optional[str] = args.failure_message
    verbosity_choice = args.verbosity
    extra_options: list[str] = []

    def step_advanced() -> None:
        nonlocal advanced_requested, advanced_prompt_shown
        any_overrides = any(getattr(args, field, None) is not None for field in ADVANCED_OPTION_FIELDS)
        question = (
            "Configure advanced Hydra options (threads, waits, smart password tries)?"
            if not any_overrides
            else "Review or adjust advanced Hydra options supplied on the command line?"
        )
        default_choice = advanced_requested if advanced_prompt_shown else (True if any_overrides else False)
        advanced_requested = prompt_boolean(question, default=default_choice)
        advanced_prompt_shown = True

    def step_https() -> None:
        nonlocal https_result
        https_result = detect_https(request.port, request.header_dict, args.https_override)

    def step_template() -> None:
        nonlocal template_value, template_warned, last_template_value
        template_value = ensure_payload_template(parameters, template_value, False)
        if template_value:
            if not template_warned or template_value != last_template_value:
                warn_about_template_placeholders(template_value)
            template_warned = True
            last_template_value = template_value

    def step_fields() -> None:
        nonlocal username_index, password_index
        if parameters.empty():
            username_index = 0
            password_index = 1
            return
        username_index, password_index = select_fields(
            parameters.parameters,
            args.username_field,
            args.password_field,
            False,
        )

    def step_mode() -> None:
        nonlocal mode_choice
        mode_choice = choose_mode(args.mode, False, previous_mode=mode_choice)

    def get_parameter_value(index: Optional[int]) -> Optional[str]:
        if index is None or parameters.empty():
            return None
        if 0 <= index < len(parameters.parameters):
            return parameters.parameters[index].value or None
        return None

    def choose_wordlist(kind: str, current_value: Optional[str]) -> str:
        if current_value:
            keep_current = prompt_boolean(
                f"Keep current {kind} wordlist ({current_value})?",
                default=True,
            )
            if keep_current:
                return current_value
            return resolve_wordlist(kind, None, discovered_wordlists, False)
        return resolve_wordlist(kind, None, discovered_wordlists, False)

    def step_mode_inputs() -> None:
        nonlocal username_value, username_list, password_value, password_list
        username_default = get_parameter_value(username_index)
        password_default = get_parameter_value(password_index)

        if mode_choice == "password":
            if username_value is not None:
                keep_username = prompt_boolean(
                    f"Keep current username '{username_value}'?",
                    default=True,
                )
                if not keep_username:
                    username_value = prompt_text(
                        "Enter the username to test",
                        default=username_default,
                        required=True,
                    )
            else:
                username_value = prompt_text(
                    "Enter the username to test",
                    default=username_default,
                    required=True,
                )
            password_list = choose_wordlist("password", password_list)
        elif mode_choice == "username":
            fallback_password = password_default or "Password123!"
            if password_value is not None:
                keep_password = prompt_boolean(
                    f"Keep current fixed password '{password_value}'?",
                    default=True,
                )
                if not keep_password:
                    password_value = prompt_text(
                        "Password to use for all attempts",
                        default=fallback_password,
                        required=True,
                    )
            else:
                password_value = prompt_text(
                    "Password to use for all attempts",
                    default=fallback_password,
                    required=True,
                )
            username_list = choose_wordlist("username", username_list)
        else:
            username_list = choose_wordlist("username", username_list)
            password_list = choose_wordlist("password", password_list)

    def step_failure() -> None:
        nonlocal failure_message_value
        if failure_message_value:
            keep_failure = prompt_boolean(
                f"Keep current failure indicator ({failure_message_value})?",
                default=True,
            )
            if keep_failure:
                return
            failure_message_value = None
        failure_message_value = ensure_failure_message(failure_message_value, False)

    def step_additional() -> None:
        nonlocal extra_options, verbosity_choice
        extra_options, verbosity_choice = collect_additional_options(
            args,
            False,
            advanced_requested_override=advanced_requested,
            previous_verbosity=verbosity_choice,
        )

    steps = [
        step_advanced,
        step_https,
        step_template,
        step_fields,
        step_mode,
        step_mode_inputs,
        step_failure,
        step_additional,
    ]

    step_index = 0
    while step_index < len(steps):
        try:
            steps[step_index]()
        except StepBackRequested:
            if step_index > 0:
                step_index -= 1
            else:
                print("Already at the first step. Press Ctrl+C to exit if you need to quit.")
            continue
        step_index += 1

    if mode_choice is None:
        mode_choice = "both"
    if username_index is None:
        username_index = 0
    if password_index is None:
        password_index = 1 if len(parameters.parameters) > 1 else 0
    if failure_message_value is None:
        failure_message_value = ensure_failure_message(None, False)

    return InteractiveResult(
        https=https_result,
        template_override=template_value,
        username_index=username_index,
        password_index=password_index,
        mode=mode_choice,
        username_value=username_value,
        username_list=username_list,
        password_value=password_value,
        password_list=password_list,
        failure_message=failure_message_value,
        extra_options=extra_options,
    )


def ensure_failure_message(current: Optional[str], non_interactive: bool) -> str:
    if current:
        return current
    if non_interactive:
        raise RequestParseError("--failure-message is required in non-interactive mode.")
    return prompt_text(
        "Enter the failure indicator (e.g. 'invalid' or 'S=Welcome'; plain values auto-use F=)",
        required=True,
    )


def ensure_payload_template(
    parameter_set: ParameterSet,
    template_override: Optional[str],
    non_interactive: bool,
) -> Optional[str]:
    if parameter_set.style != "raw":
        return template_override
    if template_override:
        return template_override
    if non_interactive:
        raise RequestParseError(
            "Payload template is required for non-form requests. Provide --template or --template-file."
        )
    return prompt_text(
        "Enter the payload template (use ^USER^ and ^PASS^ where appropriate)",
        required=True,
    )


def warn_about_template_placeholders(template: Optional[str]) -> None:
    if not template:
        return
    missing = [placeholder for placeholder in ("^USER^", "^PASS^") if placeholder not in template]
    if missing:
        print(
            "Warning: template is missing the following placeholders: " + ", ".join(missing),
            file=sys.stderr,
        )


def output_command(command: str, output_path: Optional[str]) -> None:
    if not output_path:
        print("\nGenerated Hydra command:")
        print(command)
        return
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write(command + os.linesep)
    print(f"Hydra command written to {output_path}")


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point used by both the package and the legacy script."""

    parser = build_cli_parser()
    args = parser.parse_args(argv)

    if args.help_menu:
        print_help_menu()
        return 0

    template_override = None
    try:
        template_override = _load_template_from_args(args.template, args.template_file)
    except RequestParseError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        raw_request = read_request_file(args.request)
        request = parse_http_request(raw_request)
    except RequestParseError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if request.method not in {"GET", "POST"}:
        print(f"Unsupported HTTP method: {request.method}", file=sys.stderr)
        return 1

    parameters = gather_parameters(request)
    discovered_wordlists = discover_wordlists()

    if args.show_summary:
        print_summary(request, parameters)

    https = False
    resolved_template = template_override
    username_index = 0
    password_index = 1
    mode = args.mode or "both"
    username_value: Optional[str] = args.username
    username_list: Optional[str] = args.username_list
    password_value: Optional[str] = args.password_value
    password_list: Optional[str] = args.password_list
    failure_message: Optional[str] = args.failure_message
    extra_options: list[str] = []

    if args.non_interactive:
        try:
            https = detect_https(request.port, request.header_dict, args.https_override)
        except RequestParseError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        resolved_template = ensure_payload_template(parameters, resolved_template, True)
        warn_about_template_placeholders(resolved_template)

        if not parameters.empty():
            try:
                username_index, password_index = select_fields(
                    parameters.parameters,
                    args.username_field,
                    args.password_field,
                    True,
                )
            except RequestParseError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
        elif resolved_template is None:
            print(
                "Error: unable to identify parameters for this request. Provide a template via --template or --template-file.",
                file=sys.stderr,
            )
            return 1

        try:
            mode = choose_mode(args.mode, True)
        except RequestParseError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        if mode == "password":
            if not username_value:
                print("Error: --username is required for password brute-force mode.", file=sys.stderr)
                return 1
            if not password_list:
                password_list = resolve_wordlist(
                    "password",
                    password_list,
                    discovered_wordlists,
                    True,
                )
        elif mode == "username":
            if not password_value:
                print(
                    "Error: --password is required for username enumeration in non-interactive mode.",
                    file=sys.stderr,
                )
                return 1
            if not username_list:
                username_list = resolve_wordlist(
                    "username",
                    username_list,
                    discovered_wordlists,
                    True,
                )
        else:
            if not username_list:
                username_list = resolve_wordlist(
                    "username",
                    username_list,
                    discovered_wordlists,
                    True,
                )
            if not password_list:
                password_list = resolve_wordlist(
                    "password",
                    password_list,
                    discovered_wordlists,
                    True,
                )

        try:
            failure_message = ensure_failure_message(failure_message, True)
        except RequestParseError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        extra_options, _ = collect_additional_options(args, True)
    else:
        try:
            interactive = run_interactive_session(
                args,
                request,
                parameters,
                resolved_template,
                discovered_wordlists,
            )
        except RequestParseError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        https = interactive.https
        resolved_template = interactive.template_override
        username_index = interactive.username_index
        password_index = interactive.password_index
        mode = interactive.mode
        username_value = interactive.username_value
        username_list = interactive.username_list
        password_value = interactive.password_value
        password_list = interactive.password_list
        failure_message = interactive.failure_message
        extra_options = interactive.extra_options

    if failure_message is None:
        try:
            failure_message = ensure_failure_message(None, args.non_interactive)
        except RequestParseError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    try:
        command = build_hydra_command(
            request=request,
            https=https,
            parameters=parameters,
            username_index=username_index,
            password_index=password_index,
            mode=mode,
            username_value=username_value,
            username_list=username_list,
            password_value=password_value,
            password_list=password_list,
            failure_message=failure_message,
            custom_parameter_string=resolved_template,
            extra_options=extra_options,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        output_command(command, args.output)
    except OSError as exc:
        print(f"Error writing command: {exc}", file=sys.stderr)
        return 1

    return 0


__all__ = ["main", "build_cli_parser"]
