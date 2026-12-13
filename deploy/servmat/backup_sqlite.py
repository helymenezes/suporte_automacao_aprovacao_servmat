#!/usr/bin/env python3
"""Publish a verified standalone SQLite snapshot without stopping ServMat."""
import argparse
import os
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import time


def snapshot(source: Path, destination: Path, timeout: float = 60) -> None:
    source = source.resolve(strict=True)
    if not source.is_file():
        raise ValueError("A origem precisa ser um arquivo SQLite.")
    parent = destination.parent.resolve(strict=True)
    destination = parent / destination.name
    if destination.is_symlink() or destination.exists():
        raise FileExistsError("O destino do backup já existe.")
    fd, staging_name = tempfile.mkstemp(prefix=".servmat-backup-", dir=parent)
    os.close(fd)
    staging = Path(staging_name)
    deadline = time.monotonic() + timeout

    def progress(_status, _remaining, _total):
        if time.monotonic() >= deadline:
            raise TimeoutError("Tempo limite do backup excedido.")

    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=1)) as src:
            with closing(sqlite3.connect(staging, timeout=1)) as dst:
                src.backup(dst, pages=128, progress=progress, sleep=0.1)
                mode = dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
                if mode.lower() != "delete":
                    raise sqlite3.DatabaseError("O snapshot não ficou independente do WAL.")
                dst.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10000)
                if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise sqlite3.DatabaseError("A verificação de integridade do snapshot falhou.")
        with staging.open("rb") as output:
            os.fsync(output.fileno())
        # In the same directory/filesystem: publish atomically with no replacement.
        os.link(staging, destination)
        dirfd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    finally:
        staging.unlink(missing_ok=True)
        for suffix in ("-journal", "-wal", "-shm"):
            Path(staging_name + suffix).unlink(missing_ok=True)


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, default=Path("/dados/servmat.sqlite"))
    cli.add_argument("--output", type=Path)
    cli.add_argument("--timeout", type=float, default=60)
    args = cli.parse_args()
    if not 0 < args.timeout <= 3600:
        cli.error("--timeout deve estar entre 0 e 3600 segundos.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = args.output or Path("/backups") / f"servmat-{stamp}.sqlite"
    try:
        snapshot(args.source, destination, args.timeout)
    except (OSError, sqlite3.Error, ValueError) as exc:
        cli.exit(1, f"Backup não concluído: {exc}\n")
    print(f"Backup verificado: {destination}")


if __name__ == "__main__":
    main()
