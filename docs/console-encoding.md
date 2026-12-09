# Console encoding conventions

Console output may reach a legacy-encoded stream (Windows CP1252/CP437/CP850 pipes, `PYTHONIOENCODING=ascii`),
where a bare `print()` of an emoji raises `UnicodeEncodeError` after the real work already succeeded.

- Print anything that may contain Unicode (emoji, file paths, exception text) with
  `markdown_viewer.utils.console.safe_print`. It keeps characters the stream can encode, uses ASCII
  fallbacks (`[OK]`, `[X]`, `[!]`) for known symbols and `\uXXXX` escapes for the rest. It never
  reconfigures a stream and only needs `write()` (and optionally `flush()`).
- Log files are UTF-8; see `README.md` (Troubleshooting) for the legacy-log archive behaviour.
- Print tracebacks with `safe_print(traceback.format_exc(), file=sys.stderr, end="")`.

## Session learnings

- In subprocess tests, `stdin=DEVNULL` reports `isatty()` True on Windows; use `input=b""` instead (learned 12/8)
- Tests of strict streams must patch `sys.stdout` inside the test body (pytest capture re-installs it per phase); never alias the `setup` module as `setup_module` (pytest xunit hook name) (learned 12/8)
- A real process's stderr stays `backslashreplace` even with `PYTHONIOENCODING=...:strict`; only stdout is truly strict, so strict-stderr tests need a replaced stream (learned 12/8)
- Backslashes inside f-string expressions are a syntax error before Python 3.12; the project supports 3.11 (learned 12/8)
