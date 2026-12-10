"""Log file encoding: the RotatingFileHandler must write UTF-8 regardless of the locale."""

# pylint: disable=redefined-outer-name

import errno
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from logging.handlers import RotatingFileHandler
from unittest.mock import patch

import pytest
from flask import Flask

from markdown_viewer.app import (
    LogDestination,
    _rename_without_overwrite,
    archive_legacy_log,
    _archive_lock,
    choose_log_destination,
    configure_logging,
)

EMOJI_MESSAGE = "\u2705 caf\u00e9 \u65e5\u672c\u8a9e \U0001f4dd"


@pytest.fixture()
def logged_app(tmp_path, monkeypatch):
    """Run configure_logging() in an isolated cwd and detach/close its handlers afterwards."""
    monkeypatch.chdir(tmp_path)
    package_logger = logging.getLogger("markdown_viewer")
    previous = (list(package_logger.handlers), package_logger.level)
    app = Flask("log-encoding-test")
    configure_logging(app)
    yield app
    for logger in (app.logger, package_logger):
        for handler in list(logger.handlers):
            if isinstance(handler, RotatingFileHandler):
                logger.removeHandler(handler)
                handler.close()
    package_logger.handlers[:] = previous[0]
    package_logger.setLevel(previous[1])


def file_handler(app):
    return next(h for h in app.logger.handlers if isinstance(h, RotatingFileHandler))


def test_handler_is_configured_for_utf8(logged_app):
    assert file_handler(logged_app).encoding == "utf-8"


def test_unicode_messages_are_written_as_utf8(logged_app, tmp_path):
    logging.getLogger("markdown_viewer.exporters.word_exporter").warning(EMOJI_MESSAGE)
    logged_app.logger.info(EMOJI_MESSAGE)
    file_handler(logged_app).flush()
    text = (tmp_path / "logs" / "markdown_viewer.log").read_bytes().decode("utf-8")
    assert text.count(EMOJI_MESSAGE) == 2
    assert "Markdown Viewer startup" in text


def test_log_format_is_preserved(logged_app, tmp_path):
    logged_app.logger.warning("plain message")
    file_handler(logged_app).flush()
    line = (tmp_path / "logs" / "markdown_viewer.log").read_text(encoding="utf-8").splitlines()[-1]
    assert " WARNING [log-encoding-test] [" in line and line.endswith("plain message")


def test_rotation_keeps_unicode_intact(logged_app, tmp_path):
    handler = file_handler(logged_app)
    assert (handler.maxBytes, handler.backupCount) == (10485760, 10)
    handler.maxBytes = 400
    for index in range(12):
        logged_app.logger.warning("%s #%d", EMOJI_MESSAGE, index)
    handler.flush()
    rotated = sorted((tmp_path / "logs").glob("markdown_viewer.log.*"))
    assert rotated, "expected at least one rotated log file"
    for path in [tmp_path / "logs" / "markdown_viewer.log", *rotated]:
        assert EMOJI_MESSAGE in path.read_bytes().decode("utf-8")


# --- legacy (locale-encoded) log files written by releases before the UTF-8 fix ---------

LEGACY_SAMPLES = {
    "cp1252": "2024-01-01 old entry C:\\Users\\Jos\u00e9\\a.md\r\n".encode("cp1252"),
    "cp850": "2024-01-01 old entry \u00e9\u00fc\r\n".encode("cp850"),
    "cp932": "2024-01-01 old entry \u65e5\u672c\r\n".encode("cp932"),
    "invalid-utf8": b"2024-01-01 old \xff\xfe entry\r\n",
    "mixed": "utf8 line caf\u00e9\r\n".encode("utf-8") + b"legacy line caf\xe9\r\n",
}


def find_handler(app):
    return next((h for h in app.logger.handlers if isinstance(h, RotatingFileHandler)), None)


def start_logging(tmp_path, monkeypatch, name="startup-test"):
    """Run configure_logging() in tmp_path; returns (app, handler or None, cleanup)."""
    monkeypatch.chdir(tmp_path)
    app = Flask(name)
    configure_logging(app)
    handler = find_handler(app)

    def cleanup():
        if handler is not None:
            app.logger.removeHandler(handler)
            logging.getLogger("markdown_viewer").removeHandler(handler)
            handler.close()

    return app, handler, cleanup


def run_startup(tmp_path, monkeypatch, message=EMOJI_MESSAGE):
    app, handler, cleanup = start_logging(tmp_path, monkeypatch)
    try:
        app.logger.warning(message)
        if handler is not None:
            handler.flush()
    finally:
        cleanup()


@pytest.fixture()
def logs(tmp_path):
    path = tmp_path / "logs"
    path.mkdir()
    return path


@pytest.mark.parametrize("name", sorted(LEGACY_SAMPLES))
def test_legacy_log_is_archived_byte_for_byte_and_new_log_is_utf8(
    tmp_path, monkeypatch, logs, name
):
    legacy = LEGACY_SAMPLES[name]
    (logs / "markdown_viewer.log").write_bytes(legacy)

    run_startup(tmp_path, monkeypatch)

    assert (logs / "markdown_viewer.log.legacy").read_bytes() == legacy
    current = (logs / "markdown_viewer.log").read_bytes().decode("utf-8")  # strict
    assert EMOJI_MESSAGE in current
    assert "Previous non-UTF-8 log preserved unchanged as" in current


def test_valid_utf8_log_is_appended_not_archived(tmp_path, monkeypatch, logs):
    existing = "2024-01-01 caf\u00e9 \u2705 \u65e5\u672c\r\n".encode("utf-8")
    (logs / "markdown_viewer.log").write_bytes(existing)

    run_startup(tmp_path, monkeypatch)

    raw = (logs / "markdown_viewer.log").read_bytes()
    assert raw.startswith(existing)
    assert EMOJI_MESSAGE in raw.decode("utf-8")
    assert not list(logs.glob("*.legacy*"))


def test_ascii_only_legacy_log_is_valid_utf8_and_is_appended(tmp_path, monkeypatch, logs):
    existing = b"2024-01-01 plain ascii entry\r\n"
    (logs / "markdown_viewer.log").write_bytes(existing)
    run_startup(tmp_path, monkeypatch)
    assert (logs / "markdown_viewer.log").read_bytes().startswith(existing)
    assert not list(logs.glob("*.legacy*"))


def test_empty_log_is_not_archived(tmp_path, monkeypatch, logs):
    (logs / "markdown_viewer.log").write_bytes(b"")
    run_startup(tmp_path, monkeypatch)
    assert not list(logs.glob("*.legacy*"))
    assert EMOJI_MESSAGE in (logs / "markdown_viewer.log").read_text(encoding="utf-8")


def test_new_log_is_created_as_utf8_when_none_exists(tmp_path, monkeypatch):
    run_startup(tmp_path, monkeypatch)
    log_dir = tmp_path / "logs"
    assert EMOJI_MESSAGE in (log_dir / "markdown_viewer.log").read_bytes().decode("utf-8")
    assert not list(log_dir.glob("*.legacy*"))


def test_repeated_startups_archive_once_and_stay_utf8(tmp_path, monkeypatch, logs):
    (logs / "markdown_viewer.log").write_bytes(LEGACY_SAMPLES["cp1252"])
    for _ in range(3):
        run_startup(tmp_path, monkeypatch)
    assert [p.name for p in logs.glob("*.legacy*")] == ["markdown_viewer.log.legacy"]
    text = (logs / "markdown_viewer.log").read_bytes().decode("utf-8")
    assert text.count(EMOJI_MESSAGE) == 3


def test_existing_archive_is_never_overwritten(tmp_path, monkeypatch, logs):
    (logs / "markdown_viewer.log.legacy").write_bytes(b"older archive \xe9")
    (logs / "markdown_viewer.log").write_bytes(LEGACY_SAMPLES["cp1252"])

    run_startup(tmp_path, monkeypatch)

    assert (logs / "markdown_viewer.log.legacy").read_bytes() == b"older archive \xe9"
    assert (logs / "markdown_viewer.log.legacy-2").read_bytes() == LEGACY_SAMPLES["cp1252"]


def test_archive_is_outside_the_rotation_pattern_and_survives_rotation(tmp_path, monkeypatch, logs):
    (logs / "markdown_viewer.log").write_bytes(LEGACY_SAMPLES["cp1252"])
    app, handler, cleanup = start_logging(tmp_path, monkeypatch)
    try:
        handler.maxBytes = 300
        for index in range(60):  # more rotations than backupCount (10)
            app.logger.warning("%s #%d", EMOJI_MESSAGE, index)
        handler.flush()
    finally:
        cleanup()
    assert (logs / "markdown_viewer.log.legacy").read_bytes() == LEGACY_SAMPLES["cp1252"]
    rotated = sorted(p.name for p in logs.glob("markdown_viewer.log.[0-9]*"))
    assert len(rotated) == 10  # retention unchanged: backupCount still prunes numbered files
    for path in logs.glob("markdown_viewer.log*"):
        if ".legacy" not in path.name:
            path.read_bytes().decode("utf-8")


def test_rotated_legacy_backups_are_left_untouched(tmp_path, monkeypatch, logs):
    (logs / "markdown_viewer.log.1").write_bytes(LEGACY_SAMPLES["cp1252"])
    run_startup(tmp_path, monkeypatch)
    assert (logs / "markdown_viewer.log.1").read_bytes() == LEGACY_SAMPLES["cp1252"]
    assert not list(logs.glob("*.legacy*"))


# --- archival failure: never append UTF-8 to a legacy file; use the fixed fallback ---------

LEGACY = LEGACY_SAMPLES["cp1252"]


def deny_archive(monkeypatch, error=None):
    def denied(*_args, **_kwargs):
        raise error or PermissionError("file is in use by another process")

    monkeypatch.setattr("markdown_viewer.app._rename_without_overwrite", denied)


def test_archive_failure_logs_to_utf8_fallback_and_preserves_legacy_bytes(
    tmp_path, monkeypatch, logs, caplog
):
    (logs / "markdown_viewer.log").write_bytes(LEGACY)
    deny_archive(monkeypatch)

    with caplog.at_level(logging.WARNING):
        run_startup(tmp_path, monkeypatch)

    assert (logs / "markdown_viewer.log").read_bytes() == LEGACY  # untouched, nothing appended
    fallback = (logs / "markdown_viewer.utf8.log").read_bytes().decode("utf-8")  # strict
    assert EMOJI_MESSAGE in fallback
    assert "could not be archived; logging to" in fallback
    assert not list(logs.glob("*.legacy*"))
    assert any("could not be archived" in r.getMessage() for r in caplog.records)


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to rename a file held open")
def test_windows_file_lock_uses_fallback_then_recovers_when_released(tmp_path, monkeypatch, logs):
    main = logs / "markdown_viewer.log"
    main.write_bytes(LEGACY)
    with open(main, "ab"):  # another process (e.g. an older server) holding the log open
        run_startup(tmp_path, monkeypatch, message="while locked " + EMOJI_MESSAGE)
        assert main.read_bytes() == LEGACY
        assert "while locked" in (logs / "markdown_viewer.utf8.log").read_text(encoding="utf-8")
        assert not list(logs.glob("*.legacy*"))

    run_startup(tmp_path, monkeypatch, message="after release")  # lock gone: archive normally
    assert (logs / "markdown_viewer.log.legacy").read_bytes() == LEGACY
    assert "after release" in main.read_text(encoding="utf-8")
    assert "while locked" in (logs / "markdown_viewer.utf8.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("error", [PermissionError("denied"), OSError(30, "read-only filesystem")])
def test_rename_permission_failures_fall_back(tmp_path, monkeypatch, logs, error):
    (logs / "markdown_viewer.log").write_bytes(LEGACY)
    deny_archive(monkeypatch, error)
    run_startup(tmp_path, monkeypatch)
    assert (logs / "markdown_viewer.log").read_bytes() == LEGACY
    assert EMOJI_MESSAGE in (logs / "markdown_viewer.utf8.log").read_text(encoding="utf-8")


def test_unreadable_main_log_is_never_appended_to(tmp_path, monkeypatch, logs):
    main = logs / "markdown_viewer.log"
    main.write_bytes(LEGACY)
    real_open = open

    def selective_open(file, *args, **kwargs):
        if str(file).endswith("markdown_viewer.log") and "b" in (args[0] if args else "r"):
            raise PermissionError("denied")
        return real_open(file, *args, **kwargs)

    with patch("builtins.open", side_effect=selective_open):
        destination = choose_log_destination(str(main), str(logs / "markdown_viewer.utf8.log"))
    assert destination.path == str(logs / "markdown_viewer.utf8.log")
    assert main.read_bytes() == LEGACY and not list(logs.glob("*.legacy*"))


def test_repeated_startups_with_persistent_failure_create_no_extra_files(
    tmp_path, monkeypatch, logs
):
    (logs / "markdown_viewer.log").write_bytes(LEGACY)
    deny_archive(monkeypatch)
    for index in range(4):
        run_startup(tmp_path, monkeypatch, message=f"{EMOJI_MESSAGE} run {index}")

    assert sorted(p.name for p in logs.iterdir()) == [  # one reusable lock file, no growth
        "markdown_viewer.log",
        "markdown_viewer.log.lock",
        "markdown_viewer.utf8.log",
    ]
    assert (logs / "markdown_viewer.log").read_bytes() == LEGACY
    text = (logs / "markdown_viewer.utf8.log").read_bytes().decode("utf-8")
    assert all(f"run {i}" in text for i in range(4))


def test_existing_utf8_fallback_file_is_appended_to(tmp_path, monkeypatch, logs):
    (logs / "markdown_viewer.log").write_bytes(LEGACY)
    existing = "earlier fallback entry \u2705\r\n".encode("utf-8")
    (logs / "markdown_viewer.utf8.log").write_bytes(existing)
    deny_archive(monkeypatch)

    run_startup(tmp_path, monkeypatch)

    raw = (logs / "markdown_viewer.utf8.log").read_bytes()
    assert raw.startswith(existing)
    assert EMOJI_MESSAGE in raw.decode("utf-8")


def test_no_safe_destination_keeps_application_available_and_reports(
    tmp_path, monkeypatch, logs, caplog
):
    legacy_fallback = b"bad fallback \xe9\r\n"
    (logs / "markdown_viewer.log").write_bytes(LEGACY)
    (logs / "markdown_viewer.utf8.log").write_bytes(legacy_fallback)
    deny_archive(monkeypatch)

    with caplog.at_level(logging.WARNING):
        app, handler, cleanup = start_logging(tmp_path, monkeypatch)
    try:
        assert handler is None  # file logging disabled, startup completed
        app.logger.warning("still works")
    finally:
        cleanup()

    assert (logs / "markdown_viewer.log").read_bytes() == LEGACY
    assert (logs / "markdown_viewer.utf8.log").read_bytes() == legacy_fallback
    assert any("No UTF-8-safe log file available" in r.getMessage() for r in caplog.records)


def test_unopenable_fallback_disables_file_logging_with_a_warning(
    tmp_path, monkeypatch, logs, caplog
):
    (logs / "markdown_viewer.log").write_bytes(LEGACY)
    deny_archive(monkeypatch)

    def refuse(filename, *_args, **_kwargs):
        raise PermissionError(13, "Permission denied", filename)

    monkeypatch.setattr("markdown_viewer.app.RotatingFileHandler", refuse)
    with caplog.at_level(logging.WARNING):
        app, handler, cleanup = start_logging(tmp_path, monkeypatch)
    cleanup()

    assert handler is None
    assert any("File logging disabled" in r.getMessage() for r in caplog.records)
    assert (logs / "markdown_viewer.log").read_bytes() == LEGACY


def test_unusable_main_log_location_is_still_a_startup_error(tmp_path, monkeypatch, logs):
    def refuse(filename, *_args, **_kwargs):
        raise PermissionError(13, "Permission denied", filename)

    monkeypatch.setattr("markdown_viewer.app.RotatingFileHandler", refuse)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(PermissionError):  # unrelated filesystem errors are not swallowed
        configure_logging(Flask("main-log-denied"))


def test_fallback_keeps_rotation_settings(tmp_path, monkeypatch, logs):
    (logs / "markdown_viewer.log").write_bytes(LEGACY)
    deny_archive(monkeypatch)
    app, handler, cleanup = start_logging(tmp_path, monkeypatch)
    try:
        assert (handler.baseFilename, handler.maxBytes, handler.backupCount) == (
            str(logs / "markdown_viewer.utf8.log"),
            10485760,
            10,
        )
        handler.maxBytes = 300
        for index in range(40):
            app.logger.warning("%s #%d", EMOJI_MESSAGE, index)
        handler.flush()
    finally:
        cleanup()
    rotated = sorted(logs.glob("markdown_viewer.utf8.log.[0-9]*"))
    assert 1 <= len(rotated) <= 10
    for path in [logs / "markdown_viewer.utf8.log", *rotated]:
        path.read_bytes().decode("utf-8")
    assert (logs / "markdown_viewer.log").read_bytes() == LEGACY


# --- concurrent startup ----------------------------------------------------------------


@pytest.mark.parametrize("round_number", range(10))
def test_concurrent_startups_archive_exactly_once_without_data_loss(tmp_path, round_number):
    main = tmp_path / "markdown_viewer.log"
    fallback = tmp_path / "markdown_viewer.utf8.log"
    main.write_bytes(LEGACY)
    workers = 8
    barrier = threading.Barrier(workers)

    def start(_index):
        barrier.wait()
        return choose_log_destination(str(main), str(fallback))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(start, range(workers)))

    holders = [p for p in tmp_path.glob("markdown_viewer.log*") if p.read_bytes() == LEGACY]
    # legacy bytes exist exactly once: never lost, duplicated or replaced
    assert len(holders) == 1, (
        sorted(p.name for p in holders),
        sorted(p.name for p in tmp_path.iterdir()),
        [
            (r.path.rsplit("/", 1)[-1], r.archived and r.archived.rsplit("/", 1)[-1])
            for r in results
        ],
    )
    for result in results:
        if result.path == str(main):  # allowed to use the main log only once legacy bytes moved
            assert not main.exists() or main.read_bytes() != LEGACY
        else:
            assert result.path == str(fallback)
    # On Windows several concurrent renames of the same file can all report success; they all
    # name the same archive, so the data is still preserved exactly once.
    archives = {r.archived for r in results if r.archived}
    assert len(archives) <= 1


def test_busy_archive_lock_is_waited_for_a_bounded_time_without_touching_the_log(
    tmp_path, monkeypatch
):
    main = tmp_path / "markdown_viewer.log"
    main.write_bytes(LEGACY)
    monkeypatch.setattr("markdown_viewer.app._LOCK_TIMEOUT", 0.1)
    with _archive_lock(str(main)) as held:  # another "process" is archiving
        assert held is True
        assert archive_legacy_log(str(main)) is None
        assert main.read_bytes() == LEGACY
    assert archive_legacy_log(str(main)) == f"{main}.legacy"  # lock was released


def test_lock_left_by_a_crashed_holder_is_not_stale(tmp_path):
    main = tmp_path / "markdown_viewer.log"
    main.write_bytes(LEGACY)
    (tmp_path / "markdown_viewer.log.lock").write_bytes(b"left behind by a killed process")
    assert archive_legacy_log(str(main)) == f"{main}.legacy"


def test_archival_proceeds_when_locking_is_unsupported(tmp_path, monkeypatch):
    main = tmp_path / "markdown_viewer.log"
    main.write_bytes(LEGACY)

    def unsupported(_descriptor):
        raise OSError(errno.ENOLCK, "locking not supported")

    monkeypatch.setattr("markdown_viewer.app._try_lock", unsupported)
    assert archive_legacy_log(str(main)) == f"{main}.legacy"


def test_losing_a_startup_race_uses_the_main_log(tmp_path, monkeypatch):
    main = tmp_path / "markdown_viewer.log"
    main.write_bytes(LEGACY)

    def other_process_wins(source, target):
        os.replace(source, str(tmp_path / "archived-by-other-process.log"))
        raise FileNotFoundError(source)

    monkeypatch.setattr("markdown_viewer.app._rename_without_overwrite", other_process_wins)
    destination = choose_log_destination(str(main), str(tmp_path / "fallback.log"))
    assert destination == LogDestination(str(main), None, None)


def test_losing_a_race_to_a_fresh_utf8_log_uses_it(tmp_path, monkeypatch):
    main = tmp_path / "markdown_viewer.log"
    main.write_bytes(LEGACY)

    def other_process_wins(source, target):
        os.replace(source, str(tmp_path / "archived-by-other-process.log"))
        main.write_bytes(b"fresh utf-8 log\n")
        raise FileNotFoundError(source)

    monkeypatch.setattr("markdown_viewer.app._rename_without_overwrite", other_process_wins)
    assert choose_log_destination(str(main), str(tmp_path / "fb.log")).path == str(main)


# --- archive primitives ----------------------------------------------------------------


def test_archive_names_skip_existing_archives(tmp_path):
    main = tmp_path / "markdown_viewer.log"
    (tmp_path / "markdown_viewer.log.legacy").write_bytes(b"A\xe9")
    (tmp_path / "markdown_viewer.log.legacy-2").write_bytes(b"B\xe9")
    main.write_bytes(LEGACY)

    assert archive_legacy_log(str(main)) == f"{main}.legacy-3"
    assert (tmp_path / "markdown_viewer.log.legacy").read_bytes() == b"A\xe9"
    assert (tmp_path / "markdown_viewer.log.legacy-2").read_bytes() == b"B\xe9"
    assert (tmp_path / "markdown_viewer.log.legacy-3").read_bytes() == LEGACY


def test_archive_attempts_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr("markdown_viewer.app._MAX_ARCHIVE_ATTEMPTS", 3)
    main = tmp_path / "markdown_viewer.log"
    for suffix in ("", "-2", "-3"):
        (tmp_path / f"markdown_viewer.log.legacy{suffix}").write_bytes(b"x\xe9")
    main.write_bytes(LEGACY)
    assert archive_legacy_log(str(main)) is None
    assert main.read_bytes() == LEGACY


@pytest.mark.skipif(os.name == "nt", reason="POSIX hard-link implementation")
def test_posix_rename_never_replaces_and_rolls_back_a_failed_unlink(tmp_path, monkeypatch):
    source, target = tmp_path / "src.log", tmp_path / "dst.log"
    source.write_bytes(LEGACY)
    target.write_bytes(b"keep me")
    with pytest.raises(FileExistsError):
        _rename_without_overwrite(str(source), str(target))
    assert (source.read_bytes(), target.read_bytes()) == (LEGACY, b"keep me")

    target.unlink()
    real_unlink = os.unlink
    calls = []

    def flaky_unlink(path):
        calls.append(path)
        if len(calls) == 1:
            raise PermissionError("cannot remove source")
        real_unlink(path)

    monkeypatch.setattr("markdown_viewer.app.os.unlink", flaky_unlink)
    with pytest.raises(PermissionError):
        _rename_without_overwrite(str(source), str(target))
    assert source.read_bytes() == LEGACY and not target.exists()  # no duplicate left behind


# --- classification of existing files --------------------------------------------------


def test_missing_and_directory_paths_need_no_archive(tmp_path):
    missing = str(tmp_path / "missing.log")
    assert choose_log_destination(missing) == LogDestination(missing, None, None)
    (tmp_path / "dir.log").mkdir()
    directory = str(tmp_path / "dir.log")
    assert choose_log_destination(directory) == LogDestination(directory, None, None)


def test_large_log_is_validated_in_chunks(tmp_path, monkeypatch):
    monkeypatch.setattr("markdown_viewer.app._LOG_READ_CHUNK", 7)
    # multi-byte characters straddle every chunk boundary and must still validate
    good = tmp_path / "good.log"
    good.write_bytes(("\u65e5\u672c\u8a9e\u2705" * 50).encode("utf-8"))
    assert choose_log_destination(str(good)) == LogDestination(str(good), None, None)
    bad = tmp_path / "bad.log"
    bad.write_bytes(("\u65e5\u672c" * 50).encode("utf-8") + b"\xe9")
    assert choose_log_destination(str(bad)).archived == f"{bad}.legacy"


def test_truncated_multibyte_tail_is_treated_as_non_utf8(tmp_path):
    path = tmp_path / "cut.log"
    path.write_bytes("ok \u65e5".encode("utf-8")[:-1])
    assert choose_log_destination(str(path)).archived == f"{path}.legacy"


def test_transient_lock_is_retried_and_then_archived(tmp_path, monkeypatch):
    main = tmp_path / "markdown_viewer.log"
    main.write_bytes(LEGACY)
    real = _rename_without_overwrite
    attempts = []

    def flaky(source, target):
        attempts.append(target)
        if len(attempts) < 3:
            raise PermissionError("held open by another starting process")
        real(source, target)

    sleeps = []
    monkeypatch.setattr("markdown_viewer.app._rename_without_overwrite", flaky)
    monkeypatch.setattr("markdown_viewer.app.time.sleep", sleeps.append)

    assert archive_legacy_log(str(main)) == f"{main}.legacy"
    assert (tmp_path / "markdown_viewer.log.legacy").read_bytes() == LEGACY
    assert len(attempts) == 3 and len(sleeps) == 2  # bounded, short waits between attempts


def test_persistent_lock_gives_up_after_the_bounded_retries(tmp_path, monkeypatch):
    main = tmp_path / "markdown_viewer.log"
    main.write_bytes(LEGACY)
    calls = []

    def always_locked(_source, _target):
        calls.append(1)
        raise PermissionError("locked")

    monkeypatch.setattr("markdown_viewer.app._rename_without_overwrite", always_locked)
    monkeypatch.setattr("markdown_viewer.app.time.sleep", lambda _seconds: None)

    assert archive_legacy_log(str(main)) is None
    assert len(calls) == 4  # first attempt + 3 retries
    assert main.read_bytes() == LEGACY
