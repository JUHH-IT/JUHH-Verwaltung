"""Druck & Post (ab 0.82, REGELN Nr. 57): was per Post hinausgeht – drucken, als versendet vermerken, zurücknehmen.

Ein Register der Druckarten (`ARTEN`); heute nur `rechnung` (Rechnungen ohne E-Mail-Adresse). Eine weitere Art bekommt einen
Eintrag im Register mit denselben Funktionen, nie eine Verzweigung außerhalb. Welche Art zu einer Anfrage gehört, sagt allein `art`;
was für alle Arten gilt (welche Kennungen ins PDF dürfen, die Zahl im Menü), steht hier einmal (`pdf`, `anzahl`).

Der Postversand einer Rechnung ist eine Zeile in `mailings` mit `kanal='post'` (`postzeile`, auch aus dem Lastschrift-Dialog): damit
gilt sie überall als versendet (`sent_at`, Wartezeit der Zahlungserinnerungen, `lastschrift.notified_on`, Doppelversand-Sperre in
`versand.plan`).
"""
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable

import formate
import rechnung_pdf
from core import BEZAHLT_SQL, JAHRE_SQL, MAIL_TO_SQL, PILOT_SQL, Store

ERLEDIGT_MAX = 200
# Zeile „PLZ Ort“: 20095 Hamburg, 1010 Wien, A-1010 Wien, D-20095 Hamburg, CH-8001 Zürich
PLZ_ORT = re.compile(r'(?:[A-Z]{1,3}-)?\d{4,5}\s+\S')

Posten = dict   # id, nummer, was, empfaenger, anschrift, ort, betrag, datum, faellig, sperre; erledigt dazu versendet_am, von, nicht_zuruecknehmbar


@dataclass(frozen=True)
class Art:
    """Eine Druckart: Name in Anfragen, Titel, Einheit (Einzahl, Mehrzahl), Texte für die Seite und was sie kann.
    `pdf` bekommt nur geprüfte Kennungen (über `pdf` dieses Moduls); `vermerken` und `zuruecknehmen` prüfen in ihrer Schreibtransaktion."""
    art: str
    titel: str
    einheit: tuple[str, str]
    hinweis: str          # eine Zeile unter dem Titel: wofür die Liste da ist
    sperre_hinweis: str   # Fußzeile, wenn Posten gesperrt sind
    folge: str            # Satz im Vermerken-Dialog: was danach gilt
    offen: Callable[[Store], list[Posten]]
    erledigt: Callable[[Store], list[Posten]]
    pdf: Callable[[Store, list[int]], bytes]
    vermerken: Callable[[Store, list, str | None, str], dict]
    zuruecknehmen: Callable[[Store, int, str], None]


def art(name):
    """Druckart zum Namen einer Anfrage ('rechnung') – die einzige Übersetzung; jede andere Angabe: ValueError."""
    if not isinstance(name, str) or name not in ARTEN:
        raise ValueError('Unbekannte Druckart.')
    return ARTEN[name]


def liste(store):
    """GET /api/druck: je Druckart ihre Texte, offene Posten (mit Sperre) und die zuletzt per Post versendeten."""
    return {'arten': [{'art': a.art, 'titel': a.titel, 'einheit': list(a.einheit), 'hinweis': a.hinweis, 'sperre_hinweis': a.sperre_hinweis,
                       'folge': a.folge, 'offen': a.offen(store), 'erledigt': a.erledigt(store)} for a in ARTEN.values()]}


def anzahl(store):
    """Offene Posten ohne Sperre über alle Druckarten (Gesamtdaten `druck.offen`, Zahl im Menü und unter „Nicht versendet“)."""
    return sum(1 for a in ARTEN.values() for p in a.offen(store) if not p['sperre'])


def pdf(a, store, ids):
    """GET /api/druck.pdf: Sammel-PDF einer Art – nur Posten, die dort offen oder versendet dastehen, doppelte einmal."""
    ids = list(dict.fromkeys(ids))
    if not set(ids) <= {p['id'] for p in a.offen(store) + a.erledigt(store)}:
        raise ValueError('Nicht im Postausgang.')
    return a.pdf(store, ids)


def postzeile(db, inv, zeit, actor):
    """Postversand einer Rechnung als Zeile in `mailings` (kanal 'post') – Druck & Post und Lastschrift-Dialog schreiben dieselbe."""
    db.execute("INSERT INTO mailings(invoice_id,time,recipient,subject,status,actor,kind,kanal) VALUES(?,?,?,?,'sent',?,'invoice','post')",
               (inv['id'], zeit, f"Post: {inv['recipient']}, {', '.join(_anschrift(inv))}", f"Rechnung {inv['number']} per Post", actor))


UEBERNOMMEN = 'druck_debit_notices_uebernommen'   # Merker in settings: Zeitpunkt der letzten Übernahme
_NEUE_NOTIZEN = ("SELECT i.id,i.number,i.recipient,i.address,n.sent_on,n.actor FROM debit_notices n JOIN invoices i ON i.id=n.invoice_id "
                 "WHERE n.created>? AND NOT EXISTS (SELECT 1 FROM mailings ml WHERE ml.invoice_id=i.id AND ml.kind='invoice' AND ml.kanal='post') "
                 "ORDER BY n.sent_on,i.id")


def init(db):
    """Postversand aus dem Lastschrift-Dialog bis 0.81 (`debit_notices`) als Postzeile übernehmen – jede Zeile einmal: nur Zeilen,
    die nach der letzten Übernahme (Merker) eingetragen wurden. Ein später zurückgenommener Postversand kommt nicht wieder; nach
    einem Zurückgehen auf 0.81 dort eingetragene kommen beim nächsten Start dazu. Seit 0.82 schreibt niemand mehr `debit_notices`."""
    merker = db.execute('SELECT value FROM settings WHERE key=?', (UEBERNOMMEN,)).fetchone()
    if merker and not db.execute(_NEUE_NOTIZEN, (merker[0],)).fetchone():
        return
    jetzt = datetime.now().isoformat(timespec='seconds')
    with db:
        db.execute('BEGIN IMMEDIATE')
        merker = db.execute('SELECT value FROM settings WHERE key=?', (UEBERNOMMEN,)).fetchone()   # gleichzeitiger Start
        rows = db.execute(_NEUE_NOTIZEN, (merker[0] if merker else '',)).fetchall()
        db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (UEBERNOMMEN, jetzt))
        for r in rows:
            postzeile(db, r, r['sent_on'] + 'T12:00:00', r['actor'])
        if rows:
            db.execute('INSERT INTO audit(time,actor,action,detail) VALUES(?,?,?,?)',
                       (jetzt, 'Programm', 'Postversand aus dem Lastschrift-Dialog übernommen', json.dumps({'anzahl': len(rows)})))


# ---------------------------------------------------------------- Rechnungen ohne E-Mail-Adresse

_VON = 'FROM invoices i LEFT JOIN members m ON m.id=i.member_id'
# Postausgang: EINE Bedingung für Liste, Zahl, PDF und Vermerken (Bausteine wie Store.invoices)
OFFEN = (f"i.status='issued' AND NOT {PILOT_SQL} AND i.total>0 AND {BEZAHLT_SQL}=0 AND {MAIL_TO_SQL}='' "
         "AND NOT EXISTS (SELECT 1 FROM mailings ml WHERE ml.invoice_id=i.id AND ml.kind='invoice' AND ml.status IN ('sent','unknown'))")
# Zurücknehmen nur, solange nichts auf dem Versanddatum aufbaut – sonst der Grund
NICHT_ZURUECKNEHMBAR = ("CASE WHEN i.status!='issued' THEN 'Rechnung storniert' "
                        "WHEN EXISTS (SELECT 1 FROM debits d WHERE d.invoice_id=i.id AND d.status!='cancelled') THEN 'Lastschrift in einer Datei' "
                        "WHEN EXISTS (SELECT 1 FROM mailings r WHERE r.invoice_id=i.id AND r.kind='reminder' AND r.status IN ('sent','unknown')) "
                        "THEN 'Zahlungserinnerung versendet' END")
_SPALTEN = (f"i.id,i.number,i.kind,i.year,i.recipient,i.address,i.total,i.issued,i.due,COALESCE(m.no_mail,0) no_mail,{JAHRE_SQL} jahre,"
            "(SELECT description FROM lines WHERE invoice_id=i.id ORDER BY id LIMIT 1) titel")


def _kennung(x):
    return isinstance(x, int) and not isinstance(x, bool) and 0 < x < 2 ** 62


def _anschrift(r):
    return [z.strip() for z in r['address'].splitlines() if z.strip()]


def _posten(r):
    anschrift = _anschrift(r)
    ort = next((z for z in anschrift if PLZ_ORT.match(z)), None)
    return {'id': r['id'], 'nummer': r['number'], 'was': f"Beitrag {r['jahre'] or r['year']}" if r['kind'] == 'dues' else r['titel'] or 'Rechnung',
            'empfaenger': r['recipient'], 'anschrift': anschrift, 'ort': ort or (anschrift[-1] if anschrift else ''), 'betrag': r['total'],
            'datum': r['issued'], 'faellig': r['due'], 'sperre': 'Postausschluss' if r['no_mail'] else None if ort else 'Anschrift unvollständig'}


def _postausgang(store):
    return store.rows(f'SELECT {_SPALTEN} {_VON} WHERE {OFFEN} ORDER BY i.number')


def _rechnungen_offen(store):
    return [_posten(r) for r in _postausgang(store)]


def _rechnungen_erledigt(store):
    rows = store.rows(f"SELECT {_SPALTEN},ml.time,ml.actor,{NICHT_ZURUECKNEHMBAR} grund FROM mailings ml JOIN invoices i ON i.id=ml.invoice_id "
                      "LEFT JOIN members m ON m.id=i.member_id WHERE ml.kanal='post' "
                      "AND ml.id=(SELECT MAX(id) FROM mailings WHERE invoice_id=i.id AND kind='invoice' AND kanal='post') "
                      "ORDER BY ml.id DESC LIMIT ?", (ERLEDIGT_MAX,))
    return [{**_posten(r), 'versendet_am': r['time'][:10], 'von': r['actor'] or '', 'nicht_zuruecknehmbar': r['grund']} for r in rows]


def _rechnungen_vermerken(store, ids, am, actor):
    if not isinstance(ids, list) or not 0 < len(ids) <= rechnung_pdf.SAMMEL_MAX or not all(_kennung(i) for i in ids):
        raise ValueError(f'Bitte 1 bis {rechnung_pdf.SAMMEL_MAX} Rechnungen auswählen.')
    ids = list(dict.fromkeys(ids))
    heute = date.today().isoformat()
    tag = formate.iso(am) if am else heute
    if tag > heute:
        raise ValueError('Zur Post gegeben am: nicht in der Zukunft.')
    zeit = datetime.now().isoformat(timespec='seconds') if tag == heute else tag + 'T12:00:00'
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        offen = {r['id']: r for r in _postausgang(store)}
        for iid in ids:
            r = offen.get(iid)
            if not r:
                raise ValueError('Nicht im Postausgang.')
            if sperre := _posten(r)['sperre']:
                raise ValueError(f"{r['number']}: {sperre}.")
            if tag < r['issued']:
                raise ValueError(f"{r['number']}: Zur Post gegeben am liegt vor dem Rechnungsdatum.")
        for iid in ids:
            postzeile(store.db, offen[iid], zeit, actor)
        store.audit(actor, 'Per Post versendet', {'art': 'rechnung', 'anzahl': len(ids), 'am': tag, 'nummern': [offen[i]['number'] for i in ids]})
    return {'vermerkt': len(ids)}


def _rechnungen_zuruecknehmen(store, iid, actor):
    if not _kennung(iid):
        raise ValueError('Ungültige Angaben.')
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        r = store.db.execute(f"SELECT i.number,{NICHT_ZURUECKNEHMBAR} grund FROM invoices i WHERE i.id=? AND EXISTS "
                             "(SELECT 1 FROM mailings ml WHERE ml.invoice_id=i.id AND ml.kind='invoice' AND ml.kanal='post')", (iid,)).fetchone()
        if not r:
            raise ValueError('Kein Postversand vermerkt.')
        if r['grund']:
            raise ValueError(f"{r['number']}: nicht mehr zurücknehmbar – {r['grund']}.")
        store.db.execute("DELETE FROM mailings WHERE invoice_id=? AND kind='invoice' AND kanal='post'", (iid,))
        store.audit(actor, 'Postversand zurückgenommen', {'art': 'rechnung', 'nummer': r['number']})


RECHNUNG = Art('rechnung', 'Rechnungen ohne E-Mail', ('Rechnung', 'Rechnungen'),
               hinweis='Unbezahlte Rechnungen an Empfänger ohne E-Mail-Adresse – drucken, kuvertieren, als versendet vermerken',
               sperre_hinweis='Gesperrte gehen erst raus, wenn die Buchhaltung die Anschrift korrigiert oder die Mitgliederverwaltung '
                              'den Postausschluss klärt.',
               folge='Jede Rechnung gilt danach überall als versendet und steht nicht mehr unter „Nicht versendet“. '
                     'Bei Lastschrift zählt dieser Tag als Vorabankündigung.',
               offen=_rechnungen_offen, erledigt=_rechnungen_erledigt, pdf=rechnung_pdf.sammel, vermerken=_rechnungen_vermerken,
               zuruecknehmen=_rechnungen_zuruecknehmen)
ARTEN = {a.art: a for a in (RECHNUNG,)}
