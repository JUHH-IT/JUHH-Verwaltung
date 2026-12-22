"""Angeheftete Belege an Kontoumsätzen (ab 0.58, REGELN Nr. 40), an Eingangsrechnungen und an Kassenbelegen (ab 0.81, REGELN Nr. 56) –
ein Register der Belegträger statt einer Kopie je Träger (Wunsch Lennert Gust 22.12.2026: mehrere Belege je Eingangsrechnung und
Auslagenerstattung; Kassenbelege „ja, als Option“).

Jeder Träger hat eine Tabelle derselben Form (`umsatz_belege`, `bill_belege`, `kasse_belege`): beliebig viele Dateien je Träger, höchstens
`MAX_BELEGE`. Die Datei liegt in Daten/Belege unter `attachment` (`<Präfix>-<Träger>-<Beleg>.<Endung>`; die Belegnummer wird nie neu
vergeben, weil die Sicherung vorhandene Dateien nicht überschreibt), `name` ist der Dateiname beim Anheften.
Geprüft wird die Datei mit `verbindlichkeiten.check_file`, gespeichert von `app.save_receipt` – wie alle Belege. Nur PDF, PNG und JPG:
die E-Rechnung (XML) bleibt der Beleg, mit dem die Eingangsrechnung erfasst wird. Der Beleg, mit dem eine Eingangsrechnung bzw. ein
Kassenbeleg erfasst wird (`bills.attachment`, `bank.attachment`), ist der Hauptbeleg: er steht in keiner dieser Tabellen und wird nie
entfernt. Ein Kontoumsatz hat keinen. Welcher Träger zu einer Anfrage gehört, sagt allein `traeger`.
"""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import verbindlichkeiten

MAX_BELEGE = 20   # je Träger
ARTEN = ('.pdf', '.png', '.jpg', '.jpeg')


@dataclass(frozen=True)
class Traeger:
    """Woran Belege hängen: Art in Anfragen, Tabelle, Spalte mit der Kennung des Trägers, Präfix des Dateinamens, Wort für Protokoll
    und Meldungen, SQL, das den Träger findet und Titel, Zusatz und Hauptbeleg (Datei oder NULL) für das Vorschaufenster liefert, und
    die Adresse des Hauptbelegs (`{}` = Kennung des Trägers)."""
    art: str
    tabelle: str
    spalte: str
    praefix: str
    wort: str
    finden: str
    haupt: str = ''


UMSATZ = Traeger('umsatz', 'umsatz_belege', 'bank_id', 'Umsatz', 'Kontoumsatz',
                 "SELECT strftime('%d.%m.%Y',booked),COALESCE(name,''),NULL FROM bank WHERE id=? AND ledger='bank'")
RECHNUNG = Traeger('rechnung', 'bill_belege', 'bill_id', 'Eingang', 'Eingangsrechnung', 'SELECT number,creditor,attachment FROM bills WHERE id=?',
                   '/api/bill-file?id={}')
KASSE = Traeger('kasse', 'kasse_belege', 'bank_id', 'Kasse', 'Kassenbeleg',
                "SELECT bank_ref,COALESCE(name,reference,''),attachment FROM bank WHERE id=? AND ledger='cash'", '/api/kasse-datei?id={}')
TRAEGER = {t.art: t for t in (UMSATZ, RECHNUNG, KASSE)}


def traeger(art):
    """Träger zur Art einer Anfrage ('umsatz', 'rechnung', 'kasse') – die einzige Übersetzung; jede andere Angabe: ValueError."""
    if not isinstance(art, str) or art not in TRAEGER:
        raise ValueError('Ungültige Angaben.')
    return TRAEGER[art]


def _jetzt():
    return datetime.now().isoformat(timespec='seconds')


def _kennung(rid):
    return isinstance(rid, int) and not isinstance(rid, bool) and 0 < rid < 2 ** 62   # auch zu große Zahlen: sonst Fehler der Datenbank statt Meldung


def pruefen(store, t, tid):
    """Kennung eines Trägers prüfen: ganze Zahl, die es als Träger gibt – sonst ValueError. → (Titel, Zusatz, Hauptbeleg) aus `t.finden`"""
    if not _kennung(tid):
        raise ValueError('Ungültige Angaben.')
    zeile = store.db.execute(t.finden, (tid,)).fetchone()
    if not zeile:
        raise ValueError(f'{t.wort} nicht gefunden.')
    return zeile


def datei(name, content_b64):
    """Belegdatei prüfen wie alle Belege (`verbindlichkeiten.check_file`), aber ohne E-Rechnung: nur PDF, PNG, JPG. → (Endung, Bytes)"""
    if not str(name).lower().endswith(ARTEN):
        raise ValueError('Beleg bitte als PDF, PNG oder JPG anheften.')
    return verbindlichkeiten.check_file(name, content_b64)


def anheften(store, t, tid, name, suffix, size, actor, speichern):
    """Beleg am Träger eintragen und die Datei über `speichern(Kennung, Nummer, Dateiname)` ablegen lassen
    (app.save_receipt; scheitert das Speichern, bleibt kein Eintrag zurück). → Kennung des Belegs."""
    pruefen(store, t, tid)
    if store.db.execute(f'SELECT COUNT(*) FROM {t.tabelle} WHERE {t.spalte}=?', (tid,)).fetchone()[0] >= MAX_BELEGE:
        raise ValueError(f'Höchstens {MAX_BELEGE} Belege je {t.wort}.')
    name = ''.join(c for c in Path(str(name).replace('\\', '/')).name if c.isprintable())[:120] or 'Beleg' + suffix
    with store.db:
        rid = store.db.execute(f'INSERT INTO {t.tabelle}({t.spalte},name,size,von,am) VALUES(?,?,?,?,?)', (tid, name, size, actor, _jetzt())).lastrowid
        nummer = f'{t.praefix}-{tid}-{rid}'
        store.db.execute(f'UPDATE {t.tabelle} SET attachment=? WHERE id=?', (nummer + suffix, rid))
    try:
        speichern(rid, nummer, nummer + suffix)
    except ValueError:
        with store.db:
            store.db.execute(f'DELETE FROM {t.tabelle} WHERE id=?', (rid,))
        raise ValueError('Der Beleg konnte nicht gespeichert werden. Bitte erneut versuchen.') from None
    with store.db:
        store.audit(actor, f'{t.wort}: Beleg angeheftet', {t.spalte: tid, 'beleg': rid, 'datei': name})
    return rid


def liste(store, t, tid):
    """Angeheftete Belege eines Trägers (Kennung, Name, Größe, wer, wann), älteste zuerst."""
    return store.rows(f'SELECT id,name,size,von,am FROM {t.tabelle} WHERE {t.spalte}=? ORDER BY id', (tid,))


def alle(store, t, tid):
    """Alle Belege eines Trägers für das Vorschaufenster: Kopfzeile (`titel`, `zusatz`) und zuerst der Hauptbeleg (`haupt`, ohne
    Kennung; E-Rechnung als Sichtfassung), dann die weiteren – je mit Adresse zum Ansehen und Art 'pdf', 'bild' oder 'xml'."""
    titel, zusatz, datei = pruefen(store, t, tid)
    out = []
    if datei:
        art = _art(datei)
        out.append({'id': None, 'name': datei, 'haupt': True, 'url': t.haupt.format(tid) + ('&view=1' if art == 'xml' else ''), 'art': art})
    for x in store.rows(f'SELECT id,name,size,von,am,attachment FROM {t.tabelle} WHERE {t.spalte}=? ORDER BY id', (tid,)):
        art = _art(x.pop('attachment'))   # nicht nach `name`: der ist auf 120 Zeichen gekürzt
        out.append({**x, 'haupt': False, 'url': f"/api/beleg?art={t.art}&id={x['id']}", 'art': art})
    return {'kopf': {'titel': titel, 'zusatz': zusatz}, 'belege': out}


def _art(datei):
    endung = Path(str(datei)).suffix.lower()
    return 'xml' if endung == '.xml' else 'pdf' if endung == '.pdf' else 'bild'


def beleg(store, t, rid, folder):
    """Angehefteter Beleg mit dem Pfad seiner Datei in `folder` (Daten/Belege) – `pfad` ist None, wenn die Datei fehlt oder nicht
    dorthin gehört. Unbekannte Kennung: ValueError."""
    b = store.db.execute(f'SELECT * FROM {t.tabelle} WHERE id=?', (rid,)).fetchone() if _kennung(rid) else None
    if not b:
        raise ValueError('Beleg nicht gefunden.')
    root = Path(folder).resolve()
    target = (root / Path(str(b['attachment'] or '-')).name).resolve()
    ok = root in target.parents and target.is_file() and target.suffix in ARTEN
    return {**dict(b), 'pfad': target if ok else None}


def entfernen(store, t, rid, folder, actor):
    """Beleg vom Träger entfernen: erst die Datei in `folder` wirklich löschen, dann den Eintrag; steht im Protokoll. → Kennung des Trägers"""
    b = beleg(store, t, rid, folder)
    try:
        if b['pfad']:
            b['pfad'].unlink()
    except OSError:
        raise ValueError('Die Belegdatei ließ sich nicht löschen. Der Beleg bleibt angeheftet.') from None
    with store.db:
        store.db.execute(f'DELETE FROM {t.tabelle} WHERE id=?', (rid,))
        store.audit(actor, f'{t.wort}: Beleg entfernt', {t.spalte: b[t.spalte], 'beleg': rid, 'datei': b['name']})
    return b[t.spalte]
