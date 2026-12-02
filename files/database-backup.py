import argparse
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys
import uuid


def backup_database(source, output_directory):
    source = source.resolve()
    if not source.is_file():
        raise ValueError(f"Database does not exist or is not a regular file: {source}")

    output_directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snapshot = output_directory / f"{timestamp}-{uuid.uuid4().hex}.sqlite3"
    descriptor = os.open(snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.close(descriptor)
        with closing(
            sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True, timeout=30)
        ) as database:
            with closing(sqlite3.connect(snapshot)) as destination:
                database.backup(destination, pages=256, sleep=0.1)
                result = destination.execute("PRAGMA integrity_check").fetchall()
                if result != [("ok",)]:
                    raise RuntimeError(f"Backup integrity check failed: {result}")
    except BaseException:
        snapshot.unlink(missing_ok=True)
        raise
    return snapshot


def main():
    parser = argparse.ArgumentParser(description="Create a verified SQLite backup.")
    parser.add_argument("source", type=Path)
    parser.add_argument("output_directory", type=Path)
    arguments = parser.parse_args()
    try:
        snapshot = backup_database(arguments.source, arguments.output_directory)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        print(f"Database backup failed: {error}", file=sys.stderr)
        return 1
    print(f"Created database backup: {snapshot}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
