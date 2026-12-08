"""Begrenztes Lesen von Tabellendateien (tabellen.py) über die echten Importe – nur kleine, erfundene Dateien.

Speicher wird mit tracemalloc gemessen; ohne die Grenzen belegen dieselben Dateien ein Vielfaches."""
import io
import struct
import time
import tracemalloc
import unittest
import zipfile
from unittest import mock

import openpyxl

try:
    import msoffcrypto   # noqa: F401
except ImportError:      # Paket erst ab Python 3.11
    msoffcrypto = None

import bankimport
import kvabgleich
import mitglieder
import rpj
import tabellen
import uebernahme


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


def ole_angabe(art):
    """`xls` mit einer Angabe weit über der Dateigröße; der letzte Sektor des Stroms zeigt auf sich selbst, olefile liest also so oft,
    wie angegeben: Strom oder Mini-Stream (Wurzeleintrag) bzw. MiniFAT mit 64 MiB, oder eine DIFAT-Kette mit 100 Sektoren."""
    raw = bytearray(xls(b''))
    n = len(raw) // 512 - 3                                        # Sektoren des Workbook-Stroms; danach FAT und Verzeichnis
    fat, wurzel = 512 * (n + 1), 512 * (n + 2)
    setze = {fat + 4 * (n - 1): [n - 1]}
    setze.update({'strom': {wurzel + 248: [64 << 20]},
                  'wurzel': {wurzel + 116: [n - 1, 64 << 20], wurzel + 248: [100]},
                  'minifat': {60: [n - 1, 131_072], wurzel + 248: [100]},
                  'difat': {44: [109 + 127 * 100], 68: [0, 100], 512: [n] * 127 + [0]}}[art])
    for pos, werte in setze.items():
        struct.pack_into(f'<{len(werte)}I', raw, pos, *werte)
    return bytes(raw)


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

    @unittest.skipIf(msoffcrypto is None, 'msoffcrypto-tool nicht installiert')
    def test_ole_angabe_ueber_der_dateigroesse(self):
        for art in ('strom', 'wurzel', 'minifat', 'difat'):
            with self.subTest(art):
                raw = ole_angabe(art)
                self.assertLess(len(raw), 6000)
                start = time.monotonic()
                out, mib = spitze(mitglieder_xls, raw)
                self.assertEqual(out, 'Excel-Datei (.xls) konnte nicht gelesen werden.')
                self.assertLess(mib, 8)                                  # ohne Prüfung rund 145 MiB (64 MiB angegeben)
                self.assertLess(time.monotonic() - start, 1)            # DIFAT-Kette ohne Prüfung mehrere Sekunden

    def test_kontoauszug_wird_nicht_still_gekuerzt(self):
        zeilen = _label(0, 0, 'Datum') + _label(0, 1, 'Betrag') + b''.join(
            _label(r, 0, f'0{r}.06.2026') + _label(r, 1, '30,00') for r in range(1, 6))
        self.assertEqual(len(bank_xls(xls(zeilen))), 5)
        with mock.patch.object(bankimport, 'MAX_ROWS', 3):
            with self.assertRaisesRegex(ValueError, 'Zu viele Zeilen'):
                bank_xls(xls(zeilen))


def mappe(blaetter=None, **teile):
    """Kleine .xlsx (Standard 2 × 2) mit ersetzten Teilen: {Name: Funktion(alter Text) -> neuer Text}; `blaetter` = {Titel: Zeilen}."""
    buf = io.BytesIO()
    book = openpyxl.Workbook()
    book.remove(book.active)
    for titel, zeilen in (blaetter or {'Sheet': [['a', 'b'], [1, 2]]}).items():
        blatt = book.create_sheet(titel)
        for zeile in zeilen:
            blatt.append(zeile)
    book.save(buf)
    alt, neu = zipfile.ZipFile(io.BytesIO(buf.getvalue())), io.BytesIO()
    with zipfile.ZipFile(neu, 'w', zipfile.ZIP_DEFLATED) as z:
        for info in alt.infolist():
            daten = alt.read(info).decode()
            z.writestr(info.filename, teile[info.filename](daten) if info.filename in teile else daten)
    return neu.getvalue()


LESER = (lambda raw: mitglieder.read_table(raw, 'x.xlsx', mitglieder.map_header), uebernahme.parse, kvabgleich.parse, rpj._table)
BLATT = 'xl/worksheets/sheet1.xml'


class XlsxTests(unittest.TestCase):
    def abgelehnt(self, raw, meldung, mib=5):
        for lesen in LESER:
            out, spitze_mib = spitze(lesen, raw)
            self.assertIn(meldung, out)
            self.assertLess(spitze_mib, mib)

    def test_theme_ganz_gelesen(self):
        raw = mappe(**{'xl/theme/theme1.xml': lambda t: t.replace('?>', '?><!--' + ' ' * 30_000_000 + '-->', 1)})
        self.assertLess(len(raw), 60_000)
        self.abgelehnt(raw, 'zu groß', mib=30)                           # Abbruch nach 10 MB; ohne Prüfung rund 70 MiB je Aufruf

    def test_doctype_und_entitaeten(self):
        kern = lambda t: '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">]>' + t.replace('</dc:creator>', '&a;</dc:creator>', 1)
        self.abgelehnt(mappe(**{'docProps/core.xml': kern}), 'DOCTYPE')

    def test_zu_viele_elemente(self):
        stile = lambda t: t.replace('</styleSheet>', '<extLst>' + '<x/>' * 2000 + '</extLst></styleSheet>')
        with mock.patch.object(tabellen, 'MAX_ELEMENTE', 1000):
            self.abgelehnt(mappe(**{'xl/styles.xml': stile}), 'zu groß')
        zeilen = lambda t: t.replace('</sheetData>', '<row/>' * 50 + '</sheetData>')
        with mock.patch.object(tabellen, 'MAX_ZEILEN', 20):
            self.abgelehnt(mappe(**{BLATT: zeilen}), 'zu groß')

    def test_zu_viele_zellen_in_einer_zeile(self):
        breit = lambda t: t.replace('</row>', '<c><v>1</v></c>' * (tabellen.MAX_JE_ZEILE + 1) + '</row>', 1)
        self.abgelehnt(mappe(**{BLATT: breit}), 'zu groß')              # openpyxl legte je Zelle ein Wörterbuch an

    def test_breite_zeilen_werden_nicht_aufgefuellt(self):
        weit = lambda t: t.replace('<dimension ref="A1:B2"/>', '<dimension ref="A1:XFD202"/>').replace(
            '</sheetData>', ''.join(f'<row r="{i}"><c r="XFD{i}"><v>1</v></c></row>' for i in range(3, 203)) + '</sheetData>')
        for lesen, titel in ((uebernahme.parse, 'Umsatz 2026'), (LESER[0], 'Sheet'), (rpj._table, 'Sheet')):
            raw = mappe({titel: [['a', 'b'], [1, 2]]}, **{BLATT: weit})
            out, mib = spitze(lesen, raw)
            self.assertIsInstance(out, str)                               # Kopfzeile fehlt: Meldung
            self.assertLess(mib, 5, titel)                                # bisher je Zeile 16 384 Spalten, rund 26 MiB

    def test_uebernahme_lehnt_zu_viele_zeilen_ab(self):
        kopf = ['Valuta', 'Verwendungszweck', 'Haushaltposten', 'Betrag']
        zeile = lambda n: [f'0{n}.06.2026', f'Umsatz {n}', 8100, 10]
        with mock.patch.object(uebernahme, 'MAX_ROWS', 5, create=True):
            out, _ = spitze(uebernahme.parse, mappe({'Umsatz 2026': [kopf] + [zeile(n) for n in range(1, 8)]}))
            self.assertIn('mehr als 5 Zeilen', out)                       # nie still abschneiden
            out, _ = spitze(uebernahme.parse, mappe({'Umsatz 2026': [kopf] + [zeile(n) for n in range(1, 4)],
                                                     'Umsatz 2025': [kopf] + [zeile(n) for n in range(1, 4)]}))
            self.assertIn('Höchstens 5 Umsätze', out)

    def test_normale_mappe_bleibt_lesbar(self):
        rows = [list(r) for r in tabellen.xlsx(mappe()).active.iter_rows(values_only=True)]
        self.assertEqual(rows, [['a', 'b'], [1, 2]])


if __name__ == '__main__':
    unittest.main()
