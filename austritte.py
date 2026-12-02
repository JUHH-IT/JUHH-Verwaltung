"""Austritte aus einer Datei abgleichen (ab 0.61, REGELN Nr. 41).

Liste der Mitgliederverwaltung (Mitgliedsnummer, Vorname, Nachname, Austrittsdatum) → je Zeile das Mitglied im Programm suchen,
Vorschau zum An- und Abwählen, erst dann eintragen. Ändert nur das Austrittsdatum (`mitglieder.austritt_schreiben`); alle anderen
Spalten der Datei (Anrede, Titel, Inaktiv_Ab, Kontostand …) bleiben unbeachtet, ein vorhandener Austrittsgrund bleibt stehen.
Vorausgewählt ist nur, was sicher ist: Nummer und Name stimmen, im Programm steht noch kein Austritt."""
import mitglieder
from formate import german_date

GRUND = 'Abgleich der Austritte'            # Herkunft im Protokoll; kenntnis.GRUND macht daraus einen Sammelpunkt
WAEHLBAR = ('eintragen', 'aendern', 'pruefen')
STATES = WAEHLBAR + ('gleich', 'fehlt', 'fehler')


def _kopf(cells):
    """Kopfzeile einer Austrittsliste: wie die Mitgliederliste, aber nur mit Spalte Austritt."""
    found = mitglieder.map_header(cells)
    return found if found and 'left_on' in found else None


def _namen(row, mapping):
    text = lambda f: mitglieder._text(mitglieder._cell(row, mapping, f)) if f in mapping else ''
    if 'full_name' in mapping and 'last_name' not in mapping:
        return mitglieder.split_name(text('full_name'))
    return text('first_name'), text('last_name')


def _passt(a, b):
    """Zwei gefaltete Namen meinen dasselbe: gleich oder einer steckt im anderen (zweiter Vorname, Doppelname, „von“)."""
    return bool(a and b) and (a == b or (min(len(a), len(b)) >= 3 and (a in b or b in a)))


def vorschau(store, raw, filename, password=None):
    """Vorschau des Abgleichs: je Zeile eintragen / aendern / pruefen / gleich / fehlt / fehler – nichts wird gespeichert."""
    fold = mitglieder._fold
    _, mapping, rows = mitglieder.read_table(raw, filename, _kopf, password,
                                             'Kopfzeile nicht erkannt. Benötigt werden Mitgliedsnummer, Vorname, Nachname und Austrittsdatum.')
    if len(rows) > mitglieder.MAX_ROWS:
        raise ValueError(f'Höchstens {mitglieder.MAX_ROWS} Zeilen je Datei.')
    members = store.rows('SELECT id,number,first_name,last_name,name,kv,joined,left_on FROM members')
    by_number, stripped, by_name = {}, {}, {}
    for m in members:
        by_number[m['number']] = m
        stripped.setdefault(str(m['number']).lstrip('0'), []).append(m)
        by_name.setdefault((fold(m['first_name']), fold(m['last_name'])), []).append(m)
    seen, out = {}, []
    for row_no, row in rows:
        number = mitglieder._text(mitglieder._cell(row, mapping, 'number')) if 'number' in mapping else ''
        first, last = _namen(row, mapping)
        item = {'row_no': row_no, 'state': 'fehler', 'number': number, 'name': mitglieder._clean(f'{first} {last}'), 'left': '',
                'member_id': None, 'member': None, 'vorher': None, 'hinweis': ''}
        hints = []
        m = by_number.get(number) if number else None
        if not m and number:
            same = stripped.get(number.lstrip('0')) or []
            if len(same) == 1:
                m = same[0]
                hints.append(f"Mitgliedsnummer im Programm: {m['number']} (führende Nullen).")
        if m:
            if not last:
                hints.append('Kein Name in der Datei – nur über die Mitgliedsnummer gefunden.')
            elif not _passt(fold(last), fold(m['last_name'])):
                hints.append('Nachname weicht ab.')
            elif first and not _passt(fold(first), fold(m['first_name'])):
                hints.append('Vorname weicht ab.')
        elif last:
            same = by_name.get((fold(first), fold(last))) or []
            if len(same) == 1:
                m = same[0]
                hints.append((f'Mitgliedsnummer {number} nicht im Programm' if number else 'Keine Mitgliedsnummer in der Datei')
                             + f" – gleicher Name bei Nr. {m['number']}.")
            elif same:
                hints.append(f'{len(same)} Mitglieder mit diesem Namen – bitte im Mitglied selbst eintragen.')
        try:
            if m:
                item['member_id'], item['vorher'] = m['id'], m['left_on']
                item['member'] = {'number': m['number'], 'name': m['name'], 'kv': m['kv']}
                item['left'] = mitglieder.austritt_tag(mitglieder._cell(row, mapping, 'left_on'), m['joined']) or ''
            else:
                item['left'] = mitglieder._date(mitglieder._cell(row, mapping, 'left_on'), 'Austritt', required=False) or ''
            if not item['left']:
                raise ValueError('Austrittsdatum fehlt.')
            if not m:
                item['state'] = 'fehlt'
            elif m['id'] in seen:
                raise ValueError(f"Mitglied steht schon in Zeile {seen[m['id']]} der Datei.")
            else:
                seen[m['id']] = row_no
                item['state'] = ('gleich' if m['left_on'] == item['left'] else 'pruefen' if hints else 'aendern' if m['left_on'] else 'eintragen')
                if m['left_on'] and m['left_on'] != item['left']:
                    hints.append(f"Im Programm steht der {german_date(m['left_on'])}.")
        except ValueError as e:
            hints.insert(0, str(e))
        item['hinweis'] = ' '.join(hints)
        out.append(item)
    return {'filename': filename, 'rows': out, 'counts': {s: sum(1 for r in out if r['state'] == s) for s in STATES}}


def uebernehmen(store, prev, selected, actor):
    """Ausgewählte Zeilen der Vorschau eintragen – alles oder nichts. Jede Zeile muss noch so im Programm stehen wie in der Vorschau."""
    if not isinstance(selected, list) or any(type(n) is not int for n in selected):
        raise ValueError('Auswahl nicht lesbar.')
    chosen = set(selected)
    rows = [r for r in prev['rows'] if r['row_no'] in chosen]
    if not rows:
        raise ValueError('Keine Zeilen ausgewählt.')
    if len(rows) != len(chosen) or any(r['state'] not in WAEHLBAR for r in rows):
        raise ValueError('Nur gefundene Mitglieder mit gültigem Austrittsdatum können übernommen werden.')
    neu = geaendert = 0
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        for r in rows:
            m = store.db.execute('SELECT id,number,joined,left_on,left_reason FROM members WHERE id=? AND number=?',
                                 (r['member_id'], r['member']['number'])).fetchone()
            if not m or m['left_on'] != r['vorher']:
                raise ValueError(f"Mitglied {r['member']['number']} wurde inzwischen geändert oder gelöscht – Datei bitte erneut einlesen.")
            mitglieder.austritt_schreiben(store, m, mitglieder.austritt_tag(r['left'], m['joined']), m['left_reason'], actor, GRUND)
            neu, geaendert = neu + (not m['left_on']), geaendert + bool(m['left_on'])
        store.audit(actor, 'Austritte abgeglichen', {'datei': prev['filename'], 'eingetragen': neu, 'geaendert': geaendert})
    mitglieder.notizen_bereinigen(store)   # Austritt heute oder früher: die Notiz entfällt
    return {'eingetragen': neu, 'geaendert': geaendert}
