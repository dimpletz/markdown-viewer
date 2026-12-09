"""Unit tests for the encoding-safe console helper (RT-01..RT-08, RT-13, RT-14, RT-15)."""

import io
import sys

import pytest

from markdown_viewer.utils.console import make_encodable, safe_print


def make_stream(encoding: str, errors: str = "strict"):
    """Return (text_stream, raw_buffer) mimicking a console with a fixed encoding."""
    raw = io.BytesIO()
    return (
        io.TextIOWrapper(raw, encoding=encoding, errors=errors, newline="\n", write_through=True),
        raw,
    )


class WriteOnlyStream:
    """Minimal replaced/mocked stream: no encoding, buffer, reconfigure or flush."""

    def __init__(self, ascii_only: bool = False):
        self.chunks = []
        self._ascii_only = ascii_only

    def write(self, text):
        if self._ascii_only:
            text.encode("ascii")
        self.chunks.append(text)

    @property
    def text(self):
        return "".join(self.chunks)


def test_utf8_stream_preserves_symbols():  # RT-01
    stream, raw = make_stream("utf-8")
    safe_print("\u2705 done \u65e5\u672c", file=stream)
    assert raw.getvalue().decode("utf-8") == "\u2705 done \u65e5\u672c\n"


def test_cp1252_stream_uses_fallbacks():  # RT-02
    stream, raw = make_stream("cp1252")
    safe_print("\u2705 Rendered: out.html", file=stream)
    assert raw.getvalue().decode("cp1252") == "[OK] Rendered: out.html\n"


def test_cp1252_keeps_characters_it_supports():  # RT-14
    stream, raw = make_stream("cp1252")
    safe_print("caf\u00e9 \u2014 \u2705 \u65e5", file=stream)
    assert raw.getvalue().decode("cp1252") == "caf\u00e9 \u2014 [OK] \\u65e5\n"


def test_ascii_stream_never_raises():  # RT-03
    stream, raw = make_stream("ascii")
    safe_print("\u26a0\ufe0f  warn \u274c \U0001f4e7 caf\u00e9", file=stream)
    assert raw.getvalue().decode("ascii") == "[!]  warn [X] [mail] caf\\xe9\n"


def test_default_stream_is_looked_up_at_call_time(monkeypatch):  # RT-04
    stream, raw = make_stream("cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    safe_print("\u2705", "a", sep="|", end="!")
    assert raw.getvalue() == b"[OK]|a!"


def test_stderr_with_restricted_encoding_stays_readable():  # RT-06
    stream, raw = make_stream("ascii")
    safe_print("\u274c Error: bad file \u65e5\u672c.md", file=stream)
    assert raw.getvalue().decode("ascii") == "[X] Error: bad file \\u65e5\\u672c.md\n"


def test_write_only_mock_stream_is_supported():  # RT-07
    stream = WriteOnlyStream()
    safe_print("\u2705 ok", file=stream, flush=True)
    assert stream.text == "\u2705 ok\n"


def test_stream_without_encoding_that_rejects_unicode_falls_back():  # RT-08
    stream = WriteOnlyStream(ascii_only=True)
    safe_print("\u2705 ok", file=stream)
    assert stream.text == "[OK] ok\n"


def test_stringio_without_encoding_is_untouched():  # RT-08
    stream = io.StringIO()
    safe_print("\u2705 ok", file=stream)
    assert stream.getvalue() == "\u2705 ok\n"


def test_unknown_encoding_name_is_treated_as_ascii():  # RT-08
    assert make_encodable("\u2705 x", "no-such-codec") == "[OK] x"


def test_detached_stdout_is_ignored(monkeypatch):  # RT-08
    monkeypatch.setattr(sys, "stdout", None)
    safe_print("\u2705")


def test_exception_message_with_unicode_remains_diagnostic():  # RT-13
    stream, raw = make_stream("cp1252")
    message = str(ValueError("bad \u65e5 value"))
    safe_print(f"Error: {message}", file=stream)
    assert raw.getvalue().decode("cp1252") == "Error: bad \\u65e5 value\n"


def test_surrogate_escaped_filename_is_escaped_not_raised():  # RT-13
    stream, raw = make_stream("utf-8")
    safe_print("path \udce9.md", file=stream)
    assert raw.getvalue().decode("ascii") == "path \\udce9.md\n"


def test_stream_configuration_is_not_modified():
    stream, _ = make_stream("cp1252")
    safe_print("\u2705", file=stream)
    assert (stream.encoding, stream.errors) == ("cp1252", "strict")


def test_unrelated_io_failure_is_not_suppressed():  # RT-15
    class BrokenStream:
        encoding = "utf-8"

        def write(self, _text):
            raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        safe_print("hello", file=BrokenStream())


@pytest.mark.parametrize(
    "args, kwargs",
    [
        ((), {}),
        (("a",), {}),
        (("a", 1, None, 2.5), {}),
        (("a", "b"), {"sep": "-"}),
        (("a", "b"), {"sep": None}),
        (("a",), {"end": ""}),
        (("a",), {"end": None}),
        (("a", "b"), {"sep": "", "end": "!\n\n"}),
        (("\u2705 caf\u00e9",), {"flush": True}),
    ],
)
def test_matches_builtin_print_on_utf8_stream(args, kwargs):
    expected, actual = io.StringIO(), io.StringIO()
    print(*args, file=expected, **kwargs)
    safe_print(*args, file=actual, **kwargs)
    assert actual.getvalue() == expected.getvalue()


def test_flush_is_only_called_when_requested():
    class FlushSpy(WriteOnlyStream):
        flushes = 0

        def flush(self):
            self.flushes += 1

    stream = FlushSpy()
    safe_print("a", file=stream)
    assert stream.flushes == 0
    safe_print("a", file=stream, flush=True)
    assert stream.flushes == 1


def test_routes_to_requested_stream_only(monkeypatch, capsys):
    other = io.StringIO()
    safe_print("to-stderr", file=sys.stderr)
    safe_print("to-other", file=other)
    captured = capsys.readouterr()
    assert captured.err == "to-stderr\n"
    assert captured.out == ""
    assert other.getvalue() == "to-other\n"


def test_non_bmp_characters_use_deterministic_escapes():
    assert make_encodable("\U0001f4dd note \U0001f680", "ascii") == "\\U0001f4dd note \\U0001f680"
    assert make_encodable("\U0001f4dd", "cp1252") == "\\U0001f4dd"
    assert make_encodable("\U0001f4dd", "utf-8") == "\U0001f4dd"


def test_variation_selectors_do_not_leave_stray_escapes():
    assert make_encodable("\u26a0\ufe0f warn", "ascii") == "[!] warn"
    assert make_encodable("\u2764\ufe0e", "ascii") == "\\u2764"
    assert make_encodable("\u00a9\ufe0f", "cp1252") == "\u00a9"
    assert make_encodable("\u26a0\ufe0f", "utf-8") == "\u26a0\ufe0f"


def test_joined_emoji_sequences_stay_explicit():
    family = "\U0001f468\u200d\U0001f469"
    assert make_encodable(family, "ascii") == "\\U0001f468\\u200d\\U0001f469"
    assert make_encodable(family, "utf-8") == family


@pytest.mark.parametrize("errors", ["replace", "backslashreplace", "xmlcharrefreplace", "ignore"])
def test_non_strict_streams_get_the_same_readable_fallbacks(errors):
    stream, raw = make_stream("cp1252", errors=errors)
    safe_print("\u2705 ok \u65e5", file=stream)
    assert raw.getvalue().decode("cp1252") == "[OK] ok \\u65e5\n"


def test_fallback_retry_writes_exactly_once():
    stream = WriteOnlyStream(ascii_only=True)
    safe_print("\u2705 one", "\u274c two", file=stream)
    assert stream.chunks == ["[OK] one [X] two\n"]


def test_make_encodable_returns_ascii_text_unchanged():
    text = "plain ascii text: 123 - ok"
    assert make_encodable(text, "ascii") is text
    assert make_encodable(text, None) is text


def test_traceback_text_matches_print_exc_without_extra_newline():
    import traceback

    try:
        raise ValueError("boom")
    except ValueError:
        expected = io.StringIO()
        traceback.print_exc(file=expected)
        actual = io.StringIO()
        safe_print(traceback.format_exc(), file=actual, end="")
    assert actual.getvalue() == expected.getvalue()
    assert not actual.getvalue().endswith("\n\n")
