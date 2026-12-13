"""Turn key names such as "ctrl+c", "up" or "shift+tab" into Rex key events.

A key event is the payload of `block.event` with type "key": a physical key named after
its W3C KeyboardEvent code in snake_case (key_a, enter, arrow_up), the modifiers held,
and the text it typed. Sending the key, not raw bytes, lets the terminal encode it for
whatever mode the program is in (for example, arrow keys in application cursor mode).
"""

from __future__ import annotations

NAMED = {
    "enter": "enter", "return": "enter", "esc": "escape", "escape": "escape",
    "tab": "tab", "space": "space", "backspace": "backspace", "bs": "backspace",
    "delete": "delete", "del": "delete", "insert": "insert", "home": "home", "end": "end",
    "pgup": "page_up", "pageup": "page_up", "page_up": "page_up",
    "pgdn": "page_down", "pagedown": "page_down", "page_down": "page_down",
    "up": "arrow_up", "down": "arrow_down", "left": "arrow_left", "right": "arrow_right",
    **{f"f{i}": f"f{i}" for i in range(1, 25)},
}

# Characters on a US keyboard that are not letters or digits: char -> (key, shifted?)
PUNCT = {
    "`": ("backquote", False), "~": ("backquote", True),
    "-": ("minus", False), "_": ("minus", True),
    "=": ("equal", False), "+": ("equal", True),
    "[": ("bracket_left", False), "{": ("bracket_left", True),
    "]": ("bracket_right", False), "}": ("bracket_right", True),
    "\\": ("backslash", False), "|": ("backslash", True),
    ";": ("semicolon", False), ":": ("semicolon", True),
    "'": ("quote", False), '"': ("quote", True),
    ",": ("comma", False), "<": ("comma", True),
    ".": ("period", False), ">": ("period", True),
    "/": ("slash", False), "?": ("slash", True),
    "!": ("digit_1", True), "@": ("digit_2", True), "#": ("digit_3", True),
    "$": ("digit_4", True), "%": ("digit_5", True), "^": ("digit_6", True),
    "&": ("digit_7", True), "*": ("digit_8", True), "(": ("digit_9", True),
    ")": ("digit_0", True),
}
# The unshifted character each punctuation key types, for unshifted_codepoint.
UNSHIFTED = {"backquote": "`", "minus": "-", "equal": "=", "bracket_left": "[",
             "bracket_right": "]", "backslash": "\\", "semicolon": ";", "quote": "'",
             "comma": ",", "period": ".", "slash": "/"}

MODS = {"shift": "shift", "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "opt": "alt",
        "option": "alt", "super": "super", "cmd": "super", "win": "super", "meta": "super"}
MOD_ORDER = ["shift", "ctrl", "alt", "super"]  # the order the protocol joins them in


class KeyError_(ValueError):
    """The key name could not be understood."""


def parse_key(spec: str, action: str = "press") -> dict:
    """Parse "ctrl+shift+a", "up", "Enter", "?" into a key event payload."""
    if not spec:
        raise KeyError_("empty key")
    # "+" alone is the plus key; otherwise split on "+" ("ctrl++" means ctrl and plus).
    if spec == "+":
        parts = ["+"]
    elif spec.endswith("++"):
        parts = spec[:-2].split("+") + ["+"]
    else:
        parts = spec.split("+")
    *mod_names, name = parts
    mods = set()
    for m in mod_names:
        key = MODS.get(m.lower())
        if key is None:
            raise KeyError_(f"unknown modifier {m!r} in {spec!r}")
        mods.add(key)

    text, consumed, code = "", set(), 0
    lname = name.lower()
    if lname in NAMED:
        key = NAMED[lname]
        if key == "space":
            text, code = " ", 32
    elif len(name) == 1:
        ch = name
        if ch.isascii() and ch.isalpha():
            key = f"key_{ch.lower()}"
            code = ord(ch.lower())
            if ch.isupper():
                mods.add("shift")
                consumed.add("shift")
                text = ch
            else:
                text = ch
            if mods & {"shift"} and ch.islower():
                text = ch.upper()
                consumed.add("shift")
        elif ch.isdigit():
            key, code, text = f"digit_{ch}", ord(ch), ch
            if "shift" in mods:  # shift+1 types "!", which a caller should ask for as "!"
                text, consumed = "", set()
        elif ch in PUNCT:
            key, shifted = PUNCT[ch]
            if key.startswith("digit_"):
                code = ord(key[-1])
            else:
                code = ord(UNSHIFTED[key])
            text = ch
            if shifted:
                mods.add("shift")
                consumed.add("shift")
        else:
            raise KeyError_(f"unknown key {name!r}")
    else:
        raise KeyError_(f"unknown key {name!r}")

    # Text is what the key types; with ctrl, alt or super held it types nothing.
    if mods & {"ctrl", "alt", "super"}:
        text = ""
        consumed = set()
    join = lambda s: "+".join(m for m in MOD_ORDER if m in s)
    return {
        "key": key,
        "mods": join(mods),
        "consumed_mods": join(consumed),
        "text": text,
        "unshifted_codepoint": code,
        "composing": False,
        "action": action,
    }
