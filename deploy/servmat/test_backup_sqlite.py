from contextlib import closing
import pathlib
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).with_name("backup_sqlite.py")


class BackupTest(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.folder = pathlib.Path(td.name)
        self.source = self.folder / "live.sqlite"
        self.dest = self.folder / "restored.sqlite"

    def cli(self):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--source", str(self.source), "--output", str(self.dest)],
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_backup_online_inclui_wal_e_isola_transacao_nao_confirmada(self):
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("CREATE TABLE ativos (tag TEXT)")
            db.execute("INSERT INTO ativos VALUES ('HGG-FICTICIO')")
            db.commit()
            self.assertGreater((self.folder / "live.sqlite-wal").stat().st_size, 0)
            db.execute("INSERT INTO ativos VALUES ('NAO-CONFIRMADO')")
            result = self.cli()
            self.assertEqual(result.returncode, 0, result.stderr)
            with closing(sqlite3.connect(self.dest)) as restored:
                self.assertEqual(restored.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                self.assertEqual(restored.execute("SELECT tag FROM ativos").fetchall(), [("HGG-FICTICIO",)])
            self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o600)
            self.assertFalse((self.folder / "restored.sqlite-wal").exists())
            original = self.dest.read_bytes()
            self.assertNotEqual(self.cli().returncode, 0)
            self.assertEqual(self.dest.read_bytes(), original)

    def test_banco_invalido_nao_publica_arquivo_nem_deixa_temporario(self):
        self.source.write_bytes(b"isto nao e SQLite")
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertFalse(self.dest.exists())
        self.assertEqual(list(self.folder.glob(".servmat-backup-*")), [])


if __name__ == "__main__":
    unittest.main()
