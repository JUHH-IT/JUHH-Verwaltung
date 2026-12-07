"""Begrenztes Lesen von Tabellendateien (tabellen.py) über die echten Importe – nur kleine, erfundene Dateien.

Speicher wird mit tracemalloc gemessen; ohne die Grenzen belegen dieselben Dateien ein Vielfaches."""
import struct
import tracemalloc
import unittest
from unittest import mock

import bankimport
import mitglieder
import tabellen


def _rec(code, data=b''):
    return struct.pack('<HH', code, len(data)) + data


def _boolerr(r, c):
    return _rec(0x0205, struct.pack('<HHHBB', r, c, 0, 1, 0))


def _label(r, c, text):
    b = text.encode('latin-1')
    return _rec(0x0204, struct.pack('<HHHHB', r, c, 0, len(b), 0) + b)


def xls(zellen, blaetter=1):
    """Minimale .xls (BIFF8 im OLE-Container): `blaetter` Blatteinträge zeigen auf dasselbe Blatt mit den Zellsätzen `zellen`."""
    bof = lambda art: _rec(0x0809, struct.pack('<HHHHII', 0x0600, art, 0, 0, 0, 0))

    def blatt(pos, i):
        name = f'S{i}'.encode()
        return _rec(0x0085, struct.pack('<IBBBB', pos, 0, 0, len(name), 0) + name)
    kopf = len(bof(5)) + sum(len(blatt(0, i)) for i in range(blaetter)) + 4
    strom = bof(5) + b''.join(blatt(kopf, i) for i in range(blaetter)) + _rec(0x000A) + bof(0x10) + zellen + _rec(0x000A)
    strom = strom.ljust(max(4096, -(-len(strom) // 512) * 512), b'\0')
    n = len(strom) // 512
    assert n + 2 <= 128
    ende, frei, fat_sektor, keiner = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD, 0xFFFFFFFF
    header = (b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\0' * 16 + struct.pack('<HHHHH', 0x3E, 3, 0xFFFE, 9, 6) + b'\0' * 6
              + struct.pack('<IIIIIIIII', 0, 1, n + 1, 0, 4096, ende, 0, ende, 0) + struct.pack('<I', n) + struct.pack('<I', frei) * 108)
    fat = [i + 1 for i in range(n - 1)] + [ende, fat_sektor, ende]
    fat += [frei] * (128 - len(fat))

    def eintrag(name, typ, kind, start, groesse):
        b = (name + '\0').encode('utf-16-le')
        return (b.ljust(64, b'\0') + struct.pack('<HBB', len(b), typ, 1) + struct.pack('<III', keiner, keiner, kind)
                + b'\0' * 36 + struct.pack('<IIi', start, groesse, 0))
    verzeichnis = eintrag('Root Entry', 5, 1, ende, 0) + eintrag('Workbook', 2, keiner, 0, len(strom))
    verzeichnis += (b'\0' * 64 + struct.pack('<HBB', 0, 0, 0) + struct.pack('<III', keiner, keiner, keiner) + b'\0' * 48) * 2
    return header + strom + struct.pack('<128I', *fat) + verzeichnis


def spitze(fn, *args):
    """(Ergebnis oder ValueError-Text, höchster Speicher in MiB) eines Aufrufs."""
    tracemalloc.start()
    try:
        try:
            out = fn(*args)
        except ValueError as e:
            out = str(e)
        return out, tracemalloc.get_traced_memory()[1] / 2 ** 20
    finally:
        tracemalloc.stop()


def mitglieder_xls(raw):
    return mitglieder.read_table(raw, 'x.xls', mitglieder.map_header)


def bank_xls(raw):
    return bankimport.parse_statement(raw, 'x.xls')


class XlsTests(unittest.TestCase):
    def test_legitime_datei_mit_kurzen_zeilen(self):
        raw = xls(b''.join(_label(0, c, t) for c, t in enumerate(['Nachname', 'Vorname', 'Ort', 'E-Mail']))
                  + _label(1, 0, 'Muster') + _label(1, 1, 'Erika') + _label(1, 2, 'Hamburg'))      # Zeile kürzer als die Kopfzeile
        index, mapping, rows = mitglieder_xls(raw)
        self.assertEqual((index, [(n, r[:3]) for n, r in rows]), (0, [(2, ['Muster', 'Erika', 'Hamburg'])]))
        self.assertEqual(mapping['last_name'], 0)

    def test_angegebene_groesse_belegt_keinen_speicher(self):
        raw = xls(_boolerr(0, 255) + _boolerr(4095, 0), blaetter=4)     # zwei Zellen, Blatt „4096 × 256“, viermal eingetragen
        self.assertLess(len(raw), 6000)
        for lesen, meldung in ((mitglieder_xls, 'Kopfzeile'), (bank_xls, 'Kopfzeile')):
            out, mib = spitze(lesen, raw)
            self.assertIn(meldung, out)
            self.assertLess(mib, 8, lesen.__name__)                       # ohne Grenzen rund 40 MiB

    def test_zu_breite_zeilen_und_zu_viele_blaetter(self):
        raw = xls(b''.join(_boolerr(r, 255) for r in range(4000)))      # 48 KB: xlrd legte 4000 × 256 Zellen an
        for lesen in (mitglieder_xls, bank_xls):
            out, mib = spitze(lesen, raw)
            self.assertIn('zu groß', out)
            self.assertLess(mib, 3, lesen.__name__)
        out, _ = spitze(bank_xls, xls(_boolerr(0, 0), blaetter=tabellen.MAX_BLAETTER + 1))
        self.assertIn('Tabellenblätter', out)

    def test_kontoauszug_wird_nicht_still_gekuerzt(self):
        zeilen = _label(0, 0, 'Datum') + _label(0, 1, 'Betrag') + b''.join(
            _label(r, 0, f'0{r}.06.2026') + _label(r, 1, '30,00') for r in range(1, 6))
        self.assertEqual(len(bank_xls(xls(zeilen))), 5)
        with mock.patch.object(bankimport, 'MAX_ROWS', 3):
            with self.assertRaisesRegex(ValueError, 'Zu viele Zeilen'):
                bank_xls(xls(zeilen))


if __name__ == '__main__':
    unittest.main()
