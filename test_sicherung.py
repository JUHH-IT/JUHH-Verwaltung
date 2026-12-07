"""Tests für die tägliche automatische Sicherung (sicherung.py)."""
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

import sicherung


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / 'finanzen.sqlite3'
        con = sqlite3.connect(self.db)
        con.execute('CREATE TABLE t(x)')
        con.execute('INSERT INTO t VALUES(42)')
        con.commit()
        con.close()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_once_per_day_and_pruning(self):
        target = self.tmp / 'Sicherungen'
        first = sicherung.daily_backup(self.db, target, today=date(2026, 1, 1))
        self.assertEqual(sqlite3.connect(first).execute('SELECT x FROM t').fetchone()[0], 42)
        self.assertIsNone(sicherung.daily_backup(self.db, target, today=date(2026, 1, 1)))
        for day in range(2, 6):
            sicherung.daily_backup(self.db, target, keep=3, today=date(2026, 1, day))
        names = sorted(p.name for p in target.iterdir())
        self.assertEqual(names, ['finanzen-2026-01-03.sqlite3', 'finanzen-2026-01-04.sqlite3', 'finanzen-2026-01-05.sqlite3'])

    def test_named_backup_never_overwrites_and_keeps_per_label(self):
        target = self.tmp / 'Vor Änderungen'
        other = sicherung.named_backup(self.db, target, 'vor-anderes')
        made = [sicherung.named_backup(self.db, target, 'vor-test') for _ in range(25)]   # dieselbe Sekunde
        self.assertEqual(len(set(made)), 25)                                    # jede Sicherung eine eigene Datei, keine überschrieben
        left = sorted(target.glob('vor-test-*.sqlite3'))
        self.assertEqual(left, sorted(made)[-21:])                              # vor jeder neuen bleiben die 20 jüngsten
        self.assertTrue(other.exists())                                         # andere Anlässe zählen getrennt
        self.assertEqual({sqlite3.connect(f).execute('SELECT x FROM t').fetchone()[0] for f in left}, {42})
        manual = [sicherung.named_backup(self.db, self.tmp / 'Manuell', 'sicherung', keep=None) for _ in range(22)]
        self.assertEqual(sorted((self.tmp / 'Manuell').iterdir()), sorted(manual))   # keep=None: nie automatisch löschen

    def test_named_backup_failure_leaves_no_file(self):
        target = self.tmp / 'Vor Änderungen'
        with self.assertRaises(sqlite3.Error):
            sicherung.named_backup(self.tmp / 'fehlt' / 'x.sqlite3', target, 'vor-test')
        self.assertEqual(list(target.iterdir()), [])

    def test_missing_database(self):
        self.assertIsNone(sicherung.daily_backup(self.tmp / 'fehlt.sqlite3', self.tmp / 'S'))


if __name__ == '__main__':
    unittest.main()
