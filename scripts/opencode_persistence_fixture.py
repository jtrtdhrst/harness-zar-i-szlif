"""Bounded reproduction of the OpenCode persistence failures behind a lost tool result.

OpenCode persists ACP session state in SQLite with WAL, synchronous=NORMAL and a
hardcoded busy_timeout of 5000 ms. When a commit fails, the in-flight tool result
is never published to the ACP client: the agent keeps waiting, and the Multica
idle watchdog is the only recovery. This fixture reproduces both observed
failure modes on disposable databases in a temporary directory; it never opens a
production database and never talks to the Multica daemon.

Run it directly for JSON evidence:

    python3 scripts/opencode_persistence_fixture.py

Regressions live in scripts/test_opencode_persistence_fixture.py.
"""
import argparse
import json
import sqlite3
import tempfile
import time
from pathlib import Path

# Pragmas observed on the OpenCode task database (ZARI-646).
PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA busy_timeout=5000",
)
BUSY_TIMEOUT_MS = 5000


def _connect(path):
    db = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
    for pragma in PRAGMAS:
        db.execute(pragma)
    db.execute("CREATE TABLE IF NOT EXISTS message (id INTEGER PRIMARY KEY, body TEXT)")
    return db


# A real tool result is large enough to need new pages; a short marker would fit
# in the free space of an existing page and never reach SQLITE_FULL.
LARGE_RESULT = "x" * (1024 * 1024)


def _count(db, prefix):
    return db.execute(
        "SELECT count(*) FROM message WHERE body LIKE ?", (prefix + "%",)
    ).fetchone()[0]


def _integrity(db):
    return db.execute("PRAGMA integrity_check").fetchone()[0]


def reproduce_disk_full(directory):
    """SQLITE_FULL: the result write fails immediately and is not published."""
    db = _connect(str(Path(directory) / "disk-full.db"))
    db.execute("INSERT INTO message(body) VALUES ('tool-result')")
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    db.execute("PRAGMA max_page_count=%d" % pages)

    def attempt(body):
        started = time.monotonic()
        error = None
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO message(body) VALUES (?)", (body,))
            db.execute("COMMIT")
        except sqlite3.OperationalError as exc:
            error = str(exc)
        if db.in_transaction:
            db.execute("ROLLBACK")
        return error, round(time.monotonic() - started, 3)

    error, elapsed = attempt("lost-tool-result " + LARGE_RESULT)
    # A retry while the disk is still full reproduces the same failure.
    retry_error, _ = attempt("lost-tool-result-retry " + LARGE_RESULT)
    db.execute("PRAGMA max_page_count=%d" % (pages + 100))
    db.execute("INSERT INTO message(body) VALUES ('tool-result-after-space')")
    result = {
        "mode": "disk_full",
        "error": error,
        "elapsed_s": elapsed,
        "result_lost": _count(db, "lost-tool-result") == 0,
        "retry_while_full_error": retry_error,
        "retry_after_space_ok": _count(db, "tool-result-after-space") == 1,
        "integrity": _integrity(db),
    }
    db.close()
    return result


def reproduce_busy_timeout(directory):
    """SQLITE_BUSY: a second writer waits the hardcoded 5 s, then the result is lost."""
    path = str(Path(directory) / "busy.db")
    holder = _connect(path)
    writer = _connect(path)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("INSERT INTO message(body) VALUES ('tool-result')")

    started = time.monotonic()
    error = None
    try:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO message(body) VALUES ('lost-tool-result')")
        writer.execute("COMMIT")
    except sqlite3.OperationalError as exc:
        error = str(exc)
    elapsed = round(time.monotonic() - started, 3)
    if writer.in_transaction:
        writer.execute("ROLLBACK")

    holder.execute("COMMIT")
    writer.execute("INSERT INTO message(body) VALUES ('tool-result-after-lock')")
    result = {
        "mode": "busy_timeout",
        "error": error,
        "elapsed_s": elapsed,
        "busy_timeout_ms": BUSY_TIMEOUT_MS,
        "result_lost": _count(writer, "lost-tool-result") == 0,
        "retry_after_lock_ok": _count(writer, "tool-result-after-lock") == 1,
        "integrity": _integrity(writer),
    }
    holder.close()
    writer.close()
    return result


def reproduce_all(directory):
    return {
        "disk_full": reproduce_disk_full(directory),
        "busy_timeout": reproduce_busy_timeout(directory),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="JSON output (the default)")
    parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="opencode-persistence-") as directory:
        print(json.dumps(reproduce_all(directory), indent=2))


if __name__ == "__main__":
    main()
