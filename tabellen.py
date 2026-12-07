"""Tabellendateien aus Uploads begrenzt öffnen (Excel .xlsx und .xls) – gemeinsam für alle Importe.

Speicher und Rechenzeit hängen an festen Obergrenzen, nicht an Angaben in der Datei (Sicherheitsprüfung 12/2026):
openpyxl und xlrd legen je XML-Element bzw. je Zelle bis zur letzten Spalte einer Zeile Objekte an, eine kleine
Datei kann so Hunderte MB belegen. Was die Grenzen überschreitet, wird mit einer Meldung abgelehnt, nie gekürzt.
"""
import io
import struct
import zipfile
import zlib

MAX_SPALTEN = 60               # gelesene Spalten (breiteste Vorlage: Export der Mitgliederverwaltung, 37 Spalten)
MAX_TEILE = 1000               # Dateien im ZIP einer .xlsx
MAX_ENTPACKT = 50_000_000      # alle Teile zusammen, tatsächlich entpackt gezählt (Angaben im Verzeichnis können falsch sein)
MAX_TEIL = 10_000_000          # je Teil, den openpyxl ganz einliest (alles außer Tabellenblättern und sharedStrings, z. B. das Theme)
MAX_ELEMENTE = 200_000         # XML-Elemente außerhalb der Tabellenzeilen und Texte (openpyxl: je Element etwa 600 Byte)
MAX_ZEILEN = 1_000_000         # Tabellenzeilen und Texte (sharedStrings) zusammen (je etwa 100 Byte)
MAX_JE_ZEILE = 16_384          # Elemente in einer Zeile bzw. einem Text (Excel: höchstens 16 384 Spalten)
MAX_BLAETTER = 20              # .xls
MAX_ZELLEN = 1_000_000         # .xls: Zellen je Blatt, wie xlrd sie anlegt (jede Zeile bis zur letzten belegten Spalte)
ZU_GROSS = 'Die Excel-Datei ist zu groß oder zu verschachtelt für den Import (bitte nur die Tabelle speichern oder als CSV exportieren).'


class _Abbruch(Exception):
    pass


def _xml_pruefen(zaehler):
    """Ein Teil der Arbeitsmappe: keine DOCTYPE/ENTITY-Angabe (wie sepadatei), Elemente nach ihren Kosten in openpyxl zählen."""
    from xml.parsers import expat
    parser = expat.ParserCreate()
    stapel, zeile = [], [None, 0]              # offene Elemente; Tiefe der offenen Zeile bzw. des Texts, Elemente darin

    def verboten(*_args):
        raise _Abbruch('Excel-Datei mit DOCTYPE- oder ENTITY-Angabe wird aus Sicherheitsgründen nicht gelesen.')

    def start(name, _attrs):
        lokal = name.rpartition(':')[2]
        if zeile[0] is not None:
            zeile[1] += 1
            art, grenze = 'je_zeile', MAX_JE_ZEILE
        elif stapel and stapel[-1] in ('sheetData', 'sst'):
            if lokal in ('row', 'si'):
                zeile[0], zeile[1] = len(stapel), 0
            art, grenze = 'zeilen', MAX_ZEILEN
        else:
            art, grenze = 'elemente', MAX_ELEMENTE
        if art != 'je_zeile':
            zaehler[art] += 1
        if (zeile[1] if art == 'je_zeile' else zaehler[art]) > grenze:
            raise _Abbruch(ZU_GROSS)
        stapel.append(lokal)

    def ende(_name):
        stapel.pop()
        if zeile[0] == len(stapel):
            zeile[0] = None

    parser.StartDoctypeDeclHandler = parser.EntityDeclHandler = parser.UnparsedEntityDeclHandler = verboten
    parser.StartElementHandler, parser.EndElementHandler = start, ende
    return parser


def _pruefen(raw):
    """Vor openpyxl: Zahl und entpackte Größe der Teile, DOCTYPE/ENTITY und Zahl der Elemente begrenzen."""
    from xml.parsers import expat
    zaehler = {'elemente': 0, 'zeilen': 0}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            teile = z.infolist()
            if len(teile) > MAX_TEILE:
                raise _Abbruch(ZU_GROSS)
            frei = MAX_ENTPACKT
            for info in teile:
                parser = _xml_pruefen(zaehler)
                teil = MAX_ENTPACKT if info.filename.startswith(('xl/worksheets/', 'xl/sharedStrings')) else MAX_TEIL
                with z.open(info) as f:
                    while daten := f.read(1 << 16):
                        frei, teil = frei - len(daten), teil - len(daten)
                        if frei < 0 or teil < 0:
                            raise _Abbruch(ZU_GROSS)
                        if parser is not None:
                            try:
                                parser.Parse(daten, False)
                            except expat.ExpatError:   # kein XML (Bild, Druckeinstellung) oder fehlerhaft: openpyxl liest es nicht bzw. meldet es
                                parser = None
    except _Abbruch as e:
        raise ValueError(str(e)) from None
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError, zlib.error):
        raise ValueError('Excel-Datei (.xlsx) konnte nicht gelesen werden.') from None


def xlsx(raw, data_only=True):
    """Arbeitsmappe (.xlsx) nur lesend öffnen, nach Prüfung von Größe, Aufbau und DOCTYPE; Fehler als ValueError mit Meldung."""
    _pruefen(raw)
    import openpyxl
    try:
        return openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=data_only)
    except Exception:
        raise ValueError('Excel-Datei (.xlsx) konnte nicht gelesen werden.') from None


ZELLEN = {0x0203, 0x00FD, 0x0204, 0x00D6, 0x027E, 0x00BD, 0x0006, 0x0206, 0x0406, 0x0205, 0x0002, 0x0003, 0x0004, 0x0005}
BOF, EOF, MULRK = (0x0809, 0x0409, 0x0209, 0x0009), 0x000A, 0x00BD


def _zellen(book, index):
    """Zellen, die xlrd für ein Blatt anlegt (je Zeile bis zur letzten belegten Spalte) – gezählt, bevor das Blatt geladen wird.
    Liest die Datensätze ab derselben Stelle und in derselben Folge wie xlrd (Sheet.read), eingebettete Diagramme übersprungen."""
    mem, pos = book.mem, book._sh_abs_posn[index]
    pos += 4 + struct.unpack_from('<HH', mem, pos)[1]     # BOF des Blatts
    breite, diagramm = {}, False
    while pos + 4 <= len(mem):
        code, size = struct.unpack_from('<HH', mem, pos)
        pos += 4
        if code == EOF:
            if not diagramm:
                break
            diagramm = False
        elif code in BOF:
            diagramm = True
        elif not diagramm and code in ZELLEN and size >= 4 and pos + size <= len(mem):
            zeile, spalte = struct.unpack_from('<HH', mem, pos)
            if code == MULRK:
                spalte = struct.unpack_from('<H', mem, pos + size - 2)[0]
            breite[zeile] = max(breite.get(zeile, 0), spalte + 1)
        pos += size
    return sum(breite.values())


def xls_blaetter(raw, fehler='Excel-Datei (.xls) konnte nicht gelesen werden.'):
    """Blätter einer .xls-Datei nacheinander (xlrd, Zeilen ungleich lang); jedes Blatt wird erst geladen, wenn es dran ist, und danach entladen."""
    import xlrd
    try:
        book = xlrd.open_workbook(file_contents=raw, on_demand=True, ragged_rows=True)
    except Exception:
        raise ValueError(fehler) from None
    if book.nsheets > MAX_BLAETTER:
        raise ValueError(f'Höchstens {MAX_BLAETTER} Tabellenblätter je Excel-Datei.')
    for index in range(book.nsheets):
        try:
            zu_gross = _zellen(book, index) > MAX_ZELLEN
            sheet = None if zu_gross else book.sheet_by_index(index)
        except Exception:
            raise ValueError(fehler) from None
        if zu_gross:
            raise ValueError(ZU_GROSS)
        try:
            yield sheet
        finally:
            book.unload_sheet(index)
