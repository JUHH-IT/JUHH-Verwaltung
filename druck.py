"""Druck & Post (ab 0.82, REGELN Nr. 57): was per Post hinausgeht – drucken, als versendet vermerken, zurücknehmen.

Ein Register der Druckarten (`ARTEN`); heute nur `rechnung` (Rechnungen ohne E-Mail-Adresse). Eine weitere Art bekommt einen
Eintrag im Register mit denselben Funktionen, nie eine Verzweigung außerhalb. Welche Art zu einer Anfrage gehört, sagt allein `art`.

Der Postversand einer Rechnung ist eine Zeile in `mailings` mit `kanal='post'` (`postzeile`, auch aus dem Lastschrift-Dialog): damit
gilt sie überall als versendet (`sent_at`, Wartezeit der Zahlungserinnerungen, `lastschrift.notified_on`, Doppelversand-Sperre in
`versand.plan`).
"""
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable

import formate
import rechnung_pdf

ERLEDIGT_TAGE = 90
ERLEDIGT_MAX = 200
PLZ_ORT = re.compile(r'\d{5}\s+\S')

_VON = 'FROM invoices i LEFT JOIN members m ON m.id=i.member_id'
# Postausgang: EINE Bedingung für Liste, Zahl, PDF und Vermerken. Keine E-Mail-Adresse wie `mail_to` in Store.invoices
OFFEN = ("i.status='issued' AND NOT COALESCE(json_extract(i.snapshot,'$.pilot'),0) AND i.total>0 "
         "AND COALESCE((SELECT SUM(p.amount) FROM payments p JOIN bank b ON b.id=p.bank_id WHERE p.invoice_id=i.id AND b.state='booked'),0)=0 "
         "AND COALESCE(NULLIF(i.email,''),m.email,'')='' "
         "AND NOT EXISTS (SELECT 1 FROM mailings ml WHERE ml.invoice_id=i.id AND ml.kind='invoice' AND ml.status IN ('sent','unknown'))")
# Zurücknehmen nur, solange nichts auf dem Versanddatum aufbaut: Vorabankündigung einer Lastschrift in einer Datei, Zahlungserinnerung
KANN = ("(NOT EXISTS (SELECT 1 FROM debits d WHERE d.invoice_id=i.id AND d.status!='cancelled') "
        "AND NOT EXISTS (SELECT 1 FROM mailings r WHERE r.invoice_id=i.id AND r.kind='reminder' AND r.status IN ('sent','unknown')))")
_SPALTEN = ("i.id,i.number,i.kind,i.recipient,i.address,i.total,i.issued,i.due,COALESCE(m.no_mail,0) no_mail,"
            "COALESCE((SELECT group_concat(year,'/') FROM (SELECT DISTINCT year FROM lines WHERE invoice_id=i.id AND year IS NOT NULL ORDER BY year)),"
            "CAST(COALESCE(i.year,i.released_year) AS TEXT)) jahre,(SELECT description FROM lines WHERE invoice_id=i.id ORDER BY id LIMIT 1) titel")


@dataclass(frozen=True)
class Art:
    """Eine Druckart: Name in Anfragen, Titel, Einheit (Einzahl, Mehrzahl) und was sie kann."""
    art: str
    titel: str
    einheit: tuple
    offen: Callable
    erledigt: Callable
    pdf: Callable
    vermerken: Callable
    zuruecknehmen: Callable
    anzahl: Callable


def _kennung(x):
    return isinstance(x, int) and not isinstance(x, bool) and 0 < x < 2 ** 62


def _anschrift(r):
    return [z.strip() for z in r['address'].splitlines() if z.strip()]


def _sperre(r):
    if r['no_mail']:
        return 'Postausschluss'
    return None if any(PLZ_ORT.match(z) for z in _anschrift(r)) else 'Anschrift unvollständig'


def _posten(r):
    return {'id': r['id'], 'nummer': r['number'], 'was': f"Beitrag {r['jahre']}" if r['kind'] == 'dues' else r['titel'] or 'Rechnung',
            'empfaenger': r['recipient'], 'anschrift': _anschrift(r), 'betrag': r['total'], 'datum': r['issued'], 'faellig': r['due'],
            'sperre': _sperre(r)}


def _offene(store):
    return store.rows(f'SELECT {_SPALTEN} {_VON} WHERE {OFFEN} ORDER BY i.number')


def _rechnungen_offen(store):
    return [_posten(r) for r in _offene(store)]


def _rechnungen_erledigt(store):
    seit = (date.today() - timedelta(days=ERLEDIGT_TAGE)).isoformat()
    rows = store.rows(f"SELECT {_SPALTEN},ml.time,ml.actor,{KANN} kann FROM mailings ml JOIN invoices i ON i.id=ml.invoice_id "
                      "LEFT JOIN members m ON m.id=i.member_id WHERE ml.kanal='post' AND ml.id=(SELECT MAX(id) FROM mailings WHERE invoice_id=i.id AND kind='invoice' AND kanal='post') "
                      "AND substr(ml.time,1,10)>=? ORDER BY ml.time DESC,ml.id DESC LIMIT ?", (seit, ERLEDIGT_MAX))
    return [{**_posten(r), 'versendet_am': r['time'][:10], 'von': r['actor'] or '', 'kann_zuruecknehmen': bool(r['kann'])} for r in rows]


def _nummer(store, iid):
    row = store.db.execute('SELECT number FROM invoices WHERE id=?', (iid,)).fetchone() if _kennung(iid) else None
    return row[0] if row else iid


def _rechnungen_pdf(store, ids):
    erlaubt = {p['id'] for p in _rechnungen_offen(store) + _rechnungen_erledigt(store)}
    fremd = next((i for i in ids if i not in erlaubt), None)
    if fremd is not None:
        raise ValueError(f'Nicht im Postausgang: {_nummer(store, fremd)}.')
    return rechnung_pdf.sammel(store, ids)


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
        offen = {r['id']: r for r in _offene(store)}
        for iid in ids:
            r = offen.get(iid)
            if not r:
                raise ValueError(f'Nicht im Postausgang: {_nummer(store, iid)}.')
            if sperre := _sperre(r):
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
        r = store.db.execute(f"SELECT i.number,{KANN} kann FROM invoices i WHERE i.id=? AND EXISTS "
                             "(SELECT 1 FROM mailings ml WHERE ml.invoice_id=i.id AND ml.kind='invoice' AND ml.kanal='post')", (iid,)).fetchone()
        if not r:
            raise ValueError('Kein Postversand vermerkt.')
        if not r['kann']:
            raise ValueError(f"{r['number']}: nicht mehr zurücknehmbar – die Lastschrift steckt in einer Datei oder eine Zahlungserinnerung ist versendet.")
        store.db.execute("DELETE FROM mailings WHERE invoice_id=? AND kind='invoice' AND kanal='post'", (iid,))
        store.audit(actor, 'Postversand zurückgenommen', {'art': 'rechnung', 'nummer': r['number']})


def _rechnungen_anzahl(store):
    return sum(1 for r in _offene(store) if not _sperre(r))


def postzeile(db, inv, zeit, actor):
    """Postversand einer Rechnung als Zeile in `mailings` (kanal 'post') – Druck & Post und Lastschrift-Dialog schreiben dieselbe."""
    db.execute("INSERT INTO mailings(invoice_id,time,recipient,subject,status,actor,kind,kanal) VALUES(?,?,?,?,'sent',?,'invoice','post')",
               (inv['id'], zeit, f"Post: {inv['recipient']}, {', '.join(_anschrift(inv))}", f"Rechnung {inv['number']} per Post", actor))


UEBERNOMMEN = 'druck_debit_notices_uebernommen'   # Merker in settings


def init(db):
    """Einmalig (Merker in settings): Postversand aus dem Lastschrift-Dialog bis 0.81 (`debit_notices`) als Postzeile übernehmen.
    Danach liest niemand mehr `debit_notices` (Tabelle bleibt); ein später zurückgenommener Postversand kommt nicht wieder."""
    if db.execute('SELECT 1 FROM settings WHERE key=?', (UEBERNOMMEN,)).fetchone():
        return
    jetzt = datetime.now().isoformat(timespec='seconds')
    with db:
        if not db.execute('INSERT OR IGNORE INTO settings VALUES(?,?)', (UEBERNOMMEN, jetzt)).rowcount:
            return                                    # gleichzeitiger Start war schneller
        rows = db.execute("SELECT i.id,i.number,i.recipient,i.address,n.sent_on,n.actor FROM debit_notices n JOIN invoices i ON i.id=n.invoice_id "
                          "WHERE NOT EXISTS (SELECT 1 FROM mailings ml WHERE ml.invoice_id=i.id AND ml.kind='invoice' AND ml.kanal='post') "
                          "ORDER BY n.sent_on,i.id").fetchall()
        for r in rows:
            postzeile(db, r, r['sent_on'] + 'T12:00:00', r['actor'])
        if rows:
            db.execute('INSERT INTO audit(time,actor,action,detail) VALUES(?,?,?,?)',
                       (jetzt, 'Programm', 'Postversand aus dem Lastschrift-Dialog übernommen', json.dumps({'anzahl': len(rows)})))


RECHNUNG = Art('rechnung', 'Rechnungen ohne E-Mail', ('Rechnung', 'Rechnungen'), _rechnungen_offen, _rechnungen_erledigt, _rechnungen_pdf,
               _rechnungen_vermerken, _rechnungen_zuruecknehmen, _rechnungen_anzahl)
ARTEN = {a.art: a for a in (RECHNUNG,)}


def art(name):
    """Druckart zum Namen einer Anfrage ('rechnung') – die einzige Übersetzung; jede andere Angabe: ValueError."""
    if not isinstance(name, str) or name not in ARTEN:
        raise ValueError('Unbekannte Druckart.')
    return ARTEN[name]


def liste(store):
    """GET /api/druck: je Druckart offene Posten (mit Sperre) und die zuletzt per Post versendeten."""
    return {'arten': [{'art': a.art, 'titel': a.titel, 'einheit': list(a.einheit), 'offen': a.offen(store), 'erledigt': a.erledigt(store)}
                      for a in ARTEN.values()]}


def anzahl(store):
    """Offene Posten ohne Sperre über alle Druckarten (Gesamtdaten `druck.offen`, Zahl im Menü)."""
    return sum(a.anzahl(store) for a in ARTEN.values())
