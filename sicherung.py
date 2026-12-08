"""Automatische tägliche Sicherung der Datenbank beim Programmstart."""
import sqlite3
from datetime import date
from pathlib import Path

PREFIX = 'finanzen-'


def last_daily(backup_dir):
    """Datum (JJJJ-MM-TT) der jüngsten automatischen Sicherung oder ''."""
    try:
        days = [p.name[len(PREFIX):-len('.sqlite3')] for p in Path(backup_dir).glob(f'{PREFIX}*.sqlite3')]
    except OSError:
        return ''
    return max((d for d in days if _datum(d)), default='')   # fremde Dateien (ohne gültiges Datum im Namen) zählen nicht


def _datum(text):
    try:
        return date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def daily_backup(db_path, backup_dir, keep=30, today=None):
    """Legt höchstens eine Sicherung pro Tag an und behält die letzten ``keep`` Stände.

    Gibt den Pfad der neuen Sicherung zurück oder None, wenn nichts zu tun war.
    Verwendet die SQLite-Backup-Schnittstelle, damit auch eine geöffnete Datenbank
    konsistent gesichert wird.
    """
    db_path, backup_dir = Path(db_path), Path(backup_dir)
    if not db_path.exists():
        return None
    today = today or date.today()
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f'{PREFIX}{today.isoformat()}.sqlite3'
    if target.exists():
        return None
    partial = target.with_name(target.name + '.teilweise')
    source = sqlite3.connect(db_path)
    try:
        dest = sqlite3.connect(partial)
        try:
            source.backup(dest)
            if dest.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('Integritätsprüfung der Sicherung fehlgeschlagen.')
        finally:
            dest.close()
    finally:
        source.close()
    partial.replace(target)
    for old in sorted(backup_dir.glob(f'{PREFIX}*.sqlite3'))[:-keep]:
        old.unlink()
    return target


def mirror_files(source, target):
    """Neue Dateien (z. B. Belege) in die Sicherung kopieren; vorhandene werden nie überschrieben. Liefert die Anzahl.

    Ein vorhandener Name gilt als vollständige Kopie – deshalb entsteht jede Kopie versteckt (`.teilweise-…`) im Spiegelordner und
    bekommt ihren Namen erst nach fsync per os.link: eine abgebrochene Kopie (Platte voll, Absturz) holt der nächste Lauf nach."""
    import os
    import shutil
    import tempfile
    source, target = Path(source), Path(target)
    if not source.is_dir():
        return 0
    target.mkdir(parents=True, exist_ok=True)
    copied = 0
    for f in source.iterdir():
        if f.name.startswith('.'):   # versteckt, z. B. `.teilweise-…` eines Belegs, der gerade entsteht (app.save_receipt)
            continue
        if f.is_file() and not (target / f.name).exists():
            fd, tmp = tempfile.mkstemp(dir=target, prefix='.teilweise-')
            os.close(fd)
            try:
                shutil.copy2(f, tmp)
                with open(tmp, 'rb') as h:
                    os.fsync(h.fileno())
                os.link(tmp, target / f.name)   # nie überschreiben: kam ein paralleler Lauf zuvor, gilt seine Kopie
                copied += 1
            except FileExistsError:
                pass
            finally:
                Path(tmp).unlink(missing_ok=True)
    return copied


def named_backup(db_path, backup_dir, label, keep=20):
    """Sicherung vor einer größeren Änderung (z. B. Excel-Übernahme). Gibt den Pfad zurück.

    Überschreibt nie eine vorhandene Sicherung. Vorher bleiben je Anlass (``label``) nur die ``keep`` jüngsten Stände (None: alle),
    mit der neuen also höchstens ``keep`` + 1. Weil vor dem Anlegen aufgeräumt wird, verdrängt eine Sicherung, die der Aufrufer
    gleich wieder löscht (es wurde nichts geändert), keinen echten Stand.
    """
    from datetime import datetime
    db_path, backup_dir = Path(db_path), Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    if keep is not None:
        old = sorted(backup_dir.glob(f'{label}-[0-9]*.sqlite3'))
        for f in old[:max(0, len(old) - keep)]:
            f.unlink(missing_ok=True)
    target = backup_dir / f'{label}-{datetime.now().strftime("%Y%m%d-%H%M%S-%f")}.sqlite3'
    target.touch(exist_ok=False)   # nie eine vorhandene Sicherung überschreiben
    try:
        source = sqlite3.connect(db_path)
        try:
            dest = sqlite3.connect(target)
            try:
                source.backup(dest)
            finally:
                dest.close()
        finally:
            source.close()
    except BaseException:
        target.unlink(missing_ok=True)   # eine halbe Sicherung zählte sonst bei der Rotation mit
        raise
    return target
