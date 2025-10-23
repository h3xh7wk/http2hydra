"""Interactive prompting helpers for the CLI."""

from __future__ import annotations

from typing import Iterable, Optional

try:
    import curses
except ImportError:  # pragma: no cover - platform-specific
    curses = None  # type: ignore[assignment]

import sys


class StepBackRequested(Exception):
    """Raised when the user requests to step back to the previous prompt."""


class _MenuCancelled(Exception):
    """Backward-compatible alias for step-back handling (deprecated)."""


def _supports_interactive() -> bool:
    return curses is not None and sys.stdin.isatty() and sys.stdout.isatty()


def supports_interactive() -> bool:
    """Public helper to indicate whether curses-backed prompts are available."""

    return _supports_interactive()


def _interactive_menu(
    title: str,
    options: list[str],
    default_index: Optional[int] = None,
    allow_search: bool = True,
    allow_custom: bool = False,
    custom_label: str = "Custom value",
):
    selected_index: Optional[int] = default_index

    display_entries: list[tuple[Optional[int], str]] = [
        (idx, option) for idx, option in enumerate(options)
    ]
    if allow_custom:
        display_entries.append((None, custom_label))

    def _run(stdscr):
        nonlocal selected_index
        curses.curs_set(0)
        stdscr.keypad(True)
        query = ""
        current = 0
        top = 0

        if default_index is not None:
            for pos, (idx, _) in enumerate(display_entries):
                if idx == default_index:
                    current = pos
                    top = max(0, current - 1)
                    break

        while True:
            stdscr.erase()
            height, width = stdscr.getmaxyx()
            header = title
            stdscr.addstr(0, 0, header[: width - 1])
            instruction = (
                "Use ↑/↓ to move, Enter to select, Esc to go back. Type to search to filter."
            )
            stdscr.addstr(1, 0, instruction[: width - 1])

            filtered: list[tuple[Optional[int], str]] = []
            for entry in display_entries:
                idx, label = entry
                if allow_search and query:
                    if query.lower() not in label.lower():
                        continue
                filtered.append(entry)

            if not filtered:
                top = 0
                current = 0
                stdscr.addstr(3, 0, "No matches. Type to search or press Esc to cancel.")
            else:
                current = max(0, min(current, len(filtered) - 1))
                visible_rows = height - 3 - (1 if allow_search else 0)
                visible_rows = max(1, visible_rows)
                if current < top:
                    top = current
                elif current >= top + visible_rows:
                    top = current - visible_rows + 1
                max_top = max(0, len(filtered) - visible_rows)
                top = max(0, min(top, max_top))

                for view_row, (entry_idx, label) in enumerate(
                    filtered[top : top + visible_rows]
                ):
                    row = 3 + view_row
                    prefix = "➤ " if top + view_row == current else "  "
                    display_text = (prefix + label).ljust(width - 1)[: width - 1]
                    if top + view_row == current:
                        stdscr.attron(curses.A_REVERSE)
                        stdscr.addstr(row, 0, display_text)
                        stdscr.attroff(curses.A_REVERSE)
                    else:
                        stdscr.addstr(row, 0, display_text)

            if allow_search:
                search_text = f"Search: {query}"
                stdscr.addstr(height - 1, 0, search_text.ljust(width - 1)[: width - 1])

            key = stdscr.get_wch()

            if key in ("\n", curses.KEY_ENTER):
                if not filtered:
                    continue
                selected_index = filtered[current][0]
                return
            if key in (curses.KEY_UP, "k"):
                if filtered:
                    current = (current - 1) % len(filtered)
                continue
            if key in (curses.KEY_DOWN, "j"):
                if filtered:
                    current = (current + 1) % len(filtered)
                continue
            if key in ("\x1b",):
                raise StepBackRequested()
            if key in (curses.KEY_BACKSPACE, "\b", "\x7f"):
                if query:
                    query = query[:-1]
                    current = 0
                    top = 0
                continue
            if isinstance(key, str) and key.isprintable():
                query += key
                current = 0
                top = 0
                continue

    if curses is None:
        return default_index if default_index is not None else 0

    try:
        curses.wrapper(_run)
    except StepBackRequested:
        raise
    except curses.error:
        return default_index if default_index is not None else 0
    return selected_index


def _simple_choice(prompt: str, choices: Iterable[str], default: Optional[str]):
    normalized = {choice.lower(): choice for choice in choices}
    while True:
        suffix = f" [{default}]" if default else ""
        response = input(f"{prompt}{suffix}: ").strip()
        if not response and default:
            return default
        if response.lower() in normalized:
            return normalized[response.lower()]
        print(f"Please choose one of: {', '.join(choices)}")


def prompt_boolean(prompt: str, default: Optional[bool] = None) -> bool:
    """Prompt for a yes/no style answer."""

    default_choice: Optional[str]
    if default is True:
        default_choice = "Yes"
    elif default is False:
        default_choice = "No"
    else:
        default_choice = None

    options = ["Yes", "No"]
    default_index = 0 if default_choice == "Yes" else 1 if default_choice == "No" else 0
    if _supports_interactive():
        try:
            index = _interactive_menu(prompt, options, default_index)
        except StepBackRequested:
            raise
        if index is None:
            index = default_index
        return options[index].lower() == "yes"
    choice = _simple_choice(
        f"{prompt} (Yes/No)",
        ["yes", "no"],
        "yes" if default is True else "no" if default is False else None,
    )
    return choice.lower().startswith("yes")


def prompt_optional_int(prompt: str, display_default: Optional[int] = None, minimum: int = 1) -> Optional[int]:
    """Prompt for an optional integer value, returning ``None`` if skipped."""

    while True:
        suffix = f" [{display_default}]" if display_default is not None else ""
        response = input(f"{prompt}{suffix}: ").strip()
        if not response:
            return None
        if not response.isdigit():
            print("Enter a whole number.")
            continue
        value = int(response)
        if value < minimum:
            print(f"Enter a value greater than or equal to {minimum}.")
            continue
        return value


def prompt_choice(prompt: str, choices: Iterable[str], default: Optional[str] = None) -> str:
    """Prompt the user to pick from *choices*, returning the canonical value."""

    options = list(choices)
    default_index = options.index(default) if default in options else 0
    if _supports_interactive():
        try:
            selected = _interactive_menu(prompt, options, default_index)
        except StepBackRequested:
            raise
        if selected is None:
            selected = default_index
        return options[selected]
    return _simple_choice(prompt, options, default)


def prompt_index(
    prompt: str,
    count: int,
    exclude: Optional[int] = None,
    labels: Optional[list[str]] = None,
) -> int:
    """Prompt for an index in the range ``[1, count]``."""

    display_labels = [
        labels[idx] if labels and idx < len(labels) else f"Option {idx + 1}"
        for idx in range(count)
    ]
    available = [
        (idx, display_labels[idx])
        for idx in range(count)
        if exclude is None or idx != exclude
    ]

    def _select_from_menu() -> int:
        default_index = 0
        if exclude is not None:
            for pos, (original_idx, _) in enumerate(available):
                if original_idx == 0:
                    default_index = pos
                    break
        if _supports_interactive():
            try:
                selection = _interactive_menu(
                    prompt,
                    [label for _, label in available],
                    default_index=default_index,
                )
            except StepBackRequested:
                raise
            if selection is None:
                selection = default_index
            return available[selection][0]
        while True:
            response = input(f"{prompt}: ").strip()
            if not response:
                print("Input is required.")
                continue
            if not response.isdigit():
                print("Enter the number corresponding to your choice.")
                continue
            index = int(response)
            if not 1 <= index <= count:
                print(f"Enter a value between 1 and {count}.")
                continue
            if exclude is not None and index - 1 == exclude:
                print("Please choose a different parameter.")
                continue
            return index - 1

    return _select_from_menu()


def prompt_text(prompt: str, default: Optional[str] = None, required: bool = False) -> str:
    """Prompt for arbitrary text with optional default/required enforcement."""

    while True:
        suffix = f" [{default}]" if default else ""
        response = input(f"{prompt}{suffix}: ").strip()
        if response:
            return response
        if default is not None:
            return default
        if not required:
            return ""
        print("Input is required.")


def prompt_menu_index(
    prompt: str,
    options: list[str],
    default_index: Optional[int] = None,
    allow_custom: bool = False,
) -> Optional[int]:
    """Prompt for an index in a numbered menu.

    Returns ``None`` when ``allow_custom`` is True and the user selects the
    custom option.
    """

    if _supports_interactive():
        try:
            selection = _interactive_menu(
                prompt,
                options,
                default_index=default_index,
                allow_custom=allow_custom,
                custom_label="Custom value",
            )
        except StepBackRequested:
            raise
        return selection

    while True:
        default_token = str(default_index + 1) if default_index is not None else None
        suffix = f" [{default_token}]" if default_token is not None else ""
        response = input(f"{prompt}{suffix}: ").strip()
        if not response:
            if default_token is not None:
                return default_index
            print("Input is required.")
            continue
        if allow_custom and response == "0":
            return None
        if not response.isdigit():
            valid_range = f"0-{len(options)}" if allow_custom else f"1-{len(options)}"
            print(f"Enter a number between {valid_range}.")
            continue
        index = int(response)
        if allow_custom and index == 0:
            return None
        if not 1 <= index <= len(options):
            valid_range = f"1-{len(options)}" if not allow_custom else f"0-{len(options)}"
            print(f"Enter a number between {valid_range}.")
            continue
        return index - 1
