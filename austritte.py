"""Austritte aus einer Datei abgleichen (ab 0.61, REGELN Nr. 41).

Liste der Mitgliederverwaltung (Mitgliedsnummer, Vorname, Nachname, Austrittsdatum) → je Zeile das Mitglied im Programm suchen,
Vorschau zum An- und Abwählen, erst dann eintragen. Ändert das Austrittsdatum (`mitglieder.austritt_schreiben`), den Kontostand der
Mitgliederverwaltung (Spalte „Kontostand“, falls vorhanden) und setzt auf Wunsch einen Austrittsgrund, wo noch keiner steht
(Entscheidungen Lennert Gust 02.12.2026). Alle anderen Spalten (Anrede, Titel, Inaktiv_Ab …) bleiben unbeachtet; eine Zeile ohne
Austrittsdatum ist kein Austritt. Vorausgewählt ist nur, was sicher ist: Nummer und Name stimmen, im Programm steht noch kein Austritt.
Ab 0.68 (Wunsch Lennert Gust 10.12.2026) legt der Abgleich Ausgetretene an, die das Programm gar nicht kennt (`anlegen`): mit allen
Angaben der Datei, umgewandelt und geprüft vom Mitgliederimport (`mitglieder.preview`/`values`, keine zweite Fassung) – nur wenn weder
Nummer noch Name irgendein Mitglied treffen und die Datei die Pflichtangaben eines Mitglieds enthält (`PFLICHT`)."""
import mitglieder
from formate import german_date, money

GRUND = 'Abgleich der Austritte'            # Herkunft im Protokoll; kenntnis.GRUND macht daraus einen Sammelpunkt
WAEHLBAR = ('eintragen', 'aendern', 'pruefen', 'anlegen')   # anlegen ab 0.68: nicht im Programm, Datei vollständig
STATES = WAEHLBAR + ('gleich', 'fehlt', 'ohne', 'fehler')   # ohne = kein Austrittsdatum in der Zeile: kein Austritt
PFLICHT = (('Straße', ('street',)), ('PLZ', ('zip', 'zip_city')), ('Ort', ('city', 'zip_city')), ('Geburtsdatum', ('birth', 'birth_day')),
           ('Eintrittsdatum', ('joined',)), ('Kreisverband', ('kv', 'kv_number')))   # Spalten, ohne die mitglieder.values kein Mitglied annimmt


def _kopf(cells):
    """Kopfzeile einer Austrittsliste: wie die Mitgliederliste, aber nur mit Spalte Austritt."""
    found = mitglieder.map_header(cells)
    return found if found and 'left_on' in found else None


def _namen(row, mapping):
    text = lambda f: mitglieder._text(mitglieder._cell(row, mapping, f)) if f in mapping else ''
    if 'full_name' in mapping and 'last_name' not in mapping:
        return mitglieder.split_name(text('full_name'))
    return text('first_name'), text('last_name')


def _kontostand(cell):
    """Kontostand der Mitgliederverwaltung in Cent (Zahl der Tabelle = Euro, Text wie im Import); leere Zelle = unverändert lassen."""
    if cell is None or isinstance(cell, bool) or (isinstance(cell, str) and not mitglieder._clean(cell)):
        return None                                                # eine 0 ist ein Kontostand, eine leere Zelle nicht
    try:
        return money(f'{cell:.2f}'.replace('.', ',') if isinstance(cell, (int, float)) else mitglieder._clean(cell))
    except ValueError as e:
        raise ValueError(f'Kontostand: {e}') from None


def _passt(a, b):
    """Zwei gefaltete Namen meinen dasselbe: gleich oder einer steckt im anderen (zweiter Vorname, Doppelname, „von“)."""
    return bool(a and b) and (a == b or (min(len(a), len(b)) >= 3 and (a in b or b in a)))


def vorschau(store, raw, filename, password=None):
    """Vorschau des Abgleichs: je Zeile eintragen / aendern / pruefen / gleich / fehlt / ohne / fehler – nichts wird gespeichert."""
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
                'member_id': None, 'member': None, 'vorher': None, 'hinweis': '', 'kontostand': None}
        hints = []
        m = by_number.get(number) if number else None
        if not m and number:
            same = stripped.get(number.lstrip('0')) or []
            if len(same) == 1:
                m = same[0]
                hints.append(f"Mitgliedsnummer im Programm: {m['number']} (führende Nullen).")
            elif same:
                hints.append(f'Mitgliedsnummer passt ohne führende Nullen zu {len(same)} Mitgliedern – bitte im Mitglied selbst eintragen.')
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
            if not mitglieder._clean(mitglieder._cell(row, mapping, 'left_on')):
                item['state'] = 'ohne'                             # kein Austrittsdatum: kein Austritt (auch „Inaktiv_Ab“ zählt nicht)
                out.append(item)
                continue
            if m:
                item['member_id'], item['vorher'] = m['id'], m['left_on']
                item['member'] = {'number': m['number'], 'name': m['name'], 'kv': m['kv']}
                item['left'] = mitglieder.austritt_tag(mitglieder._cell(row, mapping, 'left_on'), m['joined']) or ''
            else:
                item['left'] = mitglieder._date(mitglieder._cell(row, mapping, 'left_on'), 'Austritt', required=False) or ''
            if 'external_balance' in mapping:
                item['kontostand'] = _kontostand(mitglieder._cell(row, mapping, 'external_balance'))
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
    fehlende = [name for name, felder in PFLICHT if not any(f in mapping for f in felder)]
    neu = [r for r in out if r['state'] == 'fehlt' and r['left'] and not r['hinweis']]   # ohne Hinweis: nichts trifft Nummer oder Name
    if neu and not fehlende:
        _anlegen(store, raw, filename, password, neu)
    return {'filename': filename, 'rows': out, 'counts': {s: sum(1 for r in out if r['state'] == s) for s in STATES},
            'kontostand': 'external_balance' in mapping, 'anlegen_fehlt': fehlende}


def _anlegen(store, raw, filename, password, neu):
    """Zeilen ohne jeden Treffer: dieselbe Zeile so lesen, wie der Mitgliederimport sie anlegen würde (`mitglieder.preview`) – passt sie,
    wird sie zu `anlegen` mit den geprüften Werten (`neu`, bleibt auf dem Server); sonst bleibt sie `fehlt` mit dem Grund."""
    import gliederung
    try:
        zeilen = {r['row_no']: r for r in mitglieder.preview(store, raw, filename, password)['rows']}
    except ValueError as e:
        for item in neu:
            item['hinweis'] = f'Anlegen nicht möglich: {e}'
        return
    for item in neu:
        z = zeilen.get(item['row_no'])
        if not z or z['action'] != 'new':
            item['hinweis'] = 'Anlegen nicht möglich: ' + ((z or {}).get('error') or 'Zeile passt nicht zum Import der Mitgliederliste.')
            continue
        v, hints = dict(z['values']), [z['warning']] if z['warning'] else []
        if z['new_ov']:                                            # unbekannten Ortsverband legt der Abgleich nicht an
            v['ov_id'] = None
            hints.append(f"Ortsverband „{gliederung.label(z['new_ov'])}“ nicht im Programm – ohne Ortsverband angelegt.")
        if v['left_on'] != item['left']:
            item['hinweis'] = 'Anlegen nicht möglich: Austrittsdatum laut Import abweichend.'
            continue
        item.update(state='anlegen', neu=v, kv=v['kv'], hinweis=' '.join(hints))


def uebernehmen(store, prev, selected, actor, grund=None):
    """Ausgewählte Zeilen der Vorschau eintragen – alles oder nichts. Jede Zeile muss noch so im Programm stehen wie in der Vorschau.
    `grund`: Austrittsgrund für alle gewählten Mitglieder, bei denen noch keiner steht (freiwillig)."""
    if grund is not None and not isinstance(grund, str):
        raise ValueError('Austrittsgrund: bitte als Text angeben.')
    grund = mitglieder._clean(grund) or None
    if grund and len(grund) > mitglieder.MAX_TEXT:
        raise ValueError(f'Austrittsgrund: höchstens {mitglieder.MAX_TEXT} Zeichen.')
    if not isinstance(selected, list) or any(type(n) is not int for n in selected):
        raise ValueError('Auswahl nicht lesbar.')
    chosen = set(selected)
    rows = [r for r in prev['rows'] if r['row_no'] in chosen]
    if not rows:
        raise ValueError('Keine Zeilen ausgewählt.')
    if len(rows) != len(chosen) or any(r['state'] not in WAEHLBAR for r in rows):
        raise ValueError('Nur gefundene Mitglieder mit gültigem Austrittsdatum können übernommen werden.')
    neu = geaendert = konto = angelegt = 0
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        for r in rows:
            if r['state'] == 'anlegen':                            # ab 0.68: Ausgetretene, die das Programm nicht kennt
                v = dict(r['neu'], left_reason=r['neu'].get('left_reason') or grund)
                if store.db.execute('SELECT 1 FROM members WHERE number=?', (v['number'],)).fetchone():
                    raise ValueError(f"Mitgliedsnummer {v['number']} wurde inzwischen angelegt – Datei bitte erneut einlesen.")
                if v.get('ov_id') and not store.db.execute('SELECT 1 FROM ortsverbaende WHERE id=? AND kv=?', (v['ov_id'], v['kv'])).fetchone():
                    raise ValueError('Ein Ortsverband wurde inzwischen geändert oder gelöscht – Datei bitte erneut einlesen.')
                mid = mitglieder.insert(store.db, v)
                mitglieder.record_dues(store.db, mid, None, v['dues'])
                store.audit(actor, 'Mitglied angelegt', {'id': mid, 'number': v['number'], 'grund': GRUND})
                angelegt += 1
                continue
            m = store.db.execute('SELECT id,number,joined,left_on,left_reason FROM members WHERE id=? AND number=?',
                                 (r['member_id'], r['member']['number'])).fetchone()
            if not m or m['left_on'] != r['vorher']:
                raise ValueError(f"Mitglied {r['member']['number']} wurde inzwischen geändert oder gelöscht – Datei bitte erneut einlesen.")
            mitglieder.austritt_schreiben(store, m, mitglieder.austritt_tag(r['left'], m['joined']), m['left_reason'] or grund, actor, GRUND)
            neu, geaendert = neu + (not m['left_on']), geaendert + bool(m['left_on'])
            if r['kontostand'] is not None:                        # Stand laut Mitgliederverwaltung beim Austritt (die Forderung erlischt)
                konto += store.db.execute('UPDATE members SET external_balance=? WHERE id=? AND external_balance IS NOT ?',
                                          (r['kontostand'], m['id'], r['kontostand'])).rowcount
        store.audit(actor, 'Austritte abgeglichen', {'datei': prev['filename'], 'eingetragen': neu, 'geaendert': geaendert,
                                                     'kontostand': konto, 'angelegt': angelegt, 'grund': bool(grund)})
    mitglieder.notizen_bereinigen(store)   # Austritt heute oder früher: die Notiz entfällt
    return {'eingetragen': neu, 'geaendert': geaendert, 'kontostand': konto, 'angelegt': angelegt}
