"""Encoding-safe console output.

Windows consoles and redirected pipes frequently use legacy code pages (e.g. CP1252)
that cannot represent emoji status symbols. ``print()`` then raises
``UnicodeEncodeError`` even though the real work already succeeded.

``safe_print`` keeps characters the target stream can encode, replaces the ones it
cannot with readable ASCII fallbacks, and never modifies global stream settings.
"""

import sys
from typing import Any, Dict, Optional, TextIO

# Status symbols used in CLI messages mapped to readable ASCII equivalents.
ASCII_FALLBACKS: Dict[str, str] = {
    "\u2705": "[OK]",
    "\u274c": "[X]",
    "\u26a0": "[!]",
    "\ufe0e": "",  # variation selectors only tweak the preceding symbol's presentation
    "\ufe0f": "",
    "\U0001f4e7": "[mail]",
    "\U0001f4ce": "[attachment]",
    "\u2192": "->",
    "\u2014": "-",
    "\u2013": "-",
}


def _can_encode(char: str, encoding: str) -> bool:
    try:
        char.encode(encoding)
    except UnicodeEncodeError:
        return False
    return True


def make_encodable(text: str, encoding: Optional[str]) -> str:
    """Return ``text`` rewritten so it can be encoded with ``encoding``.

    Characters the encoding supports are preserved. Unsupported characters use
    ``ASCII_FALLBACKS`` when available, otherwise a ``\\uXXXX`` escape so
    diagnostic information (e.g. a non-ASCII filename) is never lost.
    An unknown or missing encoding is treated as ASCII.
    """
    if not encoding:
        return text
    try:
        text.encode(encoding)
        return text
    except UnicodeEncodeError:
        pass
    except LookupError:
        encoding = "ascii"

    pieces = []
    for char in text:
        if _can_encode(char, encoding):
            pieces.append(char)
        elif char in ASCII_FALLBACKS:
            pieces.append(ASCII_FALLBACKS[char])
        else:
            pieces.append(char.encode("ascii", errors="backslashreplace").decode("ascii"))
    return "".join(pieces)


def safe_print(
    *values: Any,
    sep: Optional[str] = " ",
    end: Optional[str] = "\n",
    file: Optional[TextIO] = None,
    flush: bool = False,
) -> None:
    """Drop-in replacement for ``print`` that cannot fail on unencodable text.

    The target stream is looked up at call time (so replaced/captured streams are
    honoured) and only its ``write`` (and optional ``flush``) methods are used.
    ``sep=None`` and ``end=None`` mean the defaults, exactly as with ``print``.
    """
    stream = file if file is not None else sys.stdout
    if stream is None:  # pythonw / detached process: nowhere to write
        return

    separator = " " if sep is None else sep
    text = separator.join(str(value) for value in values) + ("\n" if end is None else end)
    encoding = getattr(stream, "encoding", None)
    if not isinstance(encoding, str):
        encoding = None

    try:
        stream.write(make_encodable(text, encoding))
    except UnicodeEncodeError:
        # Stream did not advertise its encoding but still rejected the text.
        stream.write(make_encodable(text, "ascii"))

    if flush and hasattr(stream, "flush"):
        stream.flush()
