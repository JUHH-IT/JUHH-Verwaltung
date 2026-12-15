"""Ämter der Mitglieder (ab 0.71, Wünsche Lennert Gust 10.12.2026: „pro Mitglied Posten eintragen …, von wann bis wann er welchen Posten
hatte“; „wenn jemand 35 wird und noch einen Posten hat, bleibt er bis Beendigung des Postens, selbst wenn er frisch gewählt ist“;
„dann ploppt das … auf, dass man festlegen muss, wann jemand ausgetreten ist …, weil dann ja auch sein Zugang erlöschen sollte“).

Entscheidungen 10.12.2026: Ämter sind Stammdaten mit einer üblichen Amtszeit (vorbelegt 2 Jahre); „bis“ leer = „von“ plus diese Amtszeit.
Ist eine Amtszeit abgelaufen, erscheint ein Hinweis: „Wiedergewählt“ legt die nächste Amtszeit an, „Amt beendet“ schließt sie ab und trägt
bei 35 oder älter auf Wunsch den Austritt zum Amtsende ein (Satzung § 2 Abs. 2) – nie ohne Klick. Ein Zugang zum Programm kann unter
Benutzer & Rollen mit einem Mitglied verknüpft werden: er endet mit dessen letztem Amt (`users.amt_bis`, rollen.GILT), ab 0.80 spätestens
mit dem Austrittstag des Mitglieds (rollen.GILT liest `members.left_on`); „gültig bis“ des
Zugangs bleibt Obergrenze. Personen mit „Verwaltung ändern“ lassen sich nicht verknüpfen, damit Amtsdaten nie den Notzugang sperren.
"""
from datetime import date, timedelta

AUSTRITTSGRUND = 'Altersgrenze nach Amtsende (Satzung § 2 Abs. 2)'
KEIN_AMT = '0000-01-01'   # users.amt_bis eines verknüpften Zugangs ohne Amtszeit: gesperrt
VORGABE = ('Landesvorsitzender', 'Stellvertretender Landesvorsitzender', 'Landesschatzmeister', 'Kreisvorsitzender',
           'Stellvertretender Kreisvorsitzender', 'Ortsvorsitzender')
MAX_NAME = 80


def init(db):
    neu = not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='aemter'").fetchone()
    db.execute('CREATE TABLE IF NOT EXISTS aemter(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, '
               'jahre INTEGER NOT NULL DEFAULT 2 CHECK(jahre BETWEEN 1 AND 10), aktiv INTEGER NOT NULL DEFAULT 1 CHECK(aktiv IN (0,1)))')
    db.execute('CREATE TABLE IF NOT EXISTS amtszeiten(id INTEGER PRIMARY KEY, member_id INTEGER NOT NULL REFERENCES members(id), '
               'amt_id INTEGER NOT NULL REFERENCES aemter(id), von TEXT NOT NULL, bis TEXT NOT NULL CHECK(bis>=von), '
               "abschluss TEXT CHECK(abschluss IN ('wiedergewaehlt','beendet')))")
    db.execute('CREATE INDEX IF NOT EXISTS amtszeiten_member ON amtszeiten(member_id)')
    if neu:
        db.executemany('INSERT INTO aemter(name) VALUES(?)', [(n,) for n in VORGABE])
    db.commit()


def _tag(value, label, required=True):
    import mitglieder
    return mitglieder._date(value, label, required)


def plus_jahre(day, jahre):
    """2026-03-14 + 2 → 2028-03-14 (29. Februar → 28. Februar)."""
    d = date.fromisoformat(day)
    try:
        return d.replace(year=d.year + jahre).isoformat()
    except ValueError:
        return d.replace(year=d.year + jahre, day=28).isoformat()


def _id(value, label):
    if type(value) is not int:
        raise ValueError(f'Bitte {label} angeben.')
    return value


# ---------------------------------------------------------------- Stammdaten

def liste(store):
    return store.rows('SELECT a.id,a.name,a.jahre,a.aktiv,(SELECT COUNT(*) FROM amtszeiten z WHERE z.amt_id=a.id) AS genutzt '
                      'FROM aemter a ORDER BY a.aktiv DESC, a.name COLLATE NOCASE')


def amt_speichern(store, data, actor):
    """Amt anlegen (ohne id) oder ändern: Name, übliche Amtszeit in Jahren (1–10), aktiv (inaktive sind nicht mehr wählbar)."""
    name = ' '.join(str(data.get('name') or '').split())
    if not name or len(name) > MAX_NAME:
        raise ValueError(f'Amt: Name fehlt oder ist länger als {MAX_NAME} Zeichen.')
    jahre = data.get('jahre', 2)
    if type(jahre) is str and jahre.strip().isdigit():
        jahre = int(jahre)
    if type(jahre) is not int or not 1 <= jahre <= 10:
        raise ValueError('Amtszeit: 1 bis 10 Jahre.')
    aktiv = 0 if data.get('aktiv') in (False, 0, '0', 'no') else 1
    with store.db:
        if store.db.execute('SELECT 1 FROM aemter WHERE name=? AND id IS NOT ?', (name, data.get('id'))).fetchone():
            raise ValueError(f'Das Amt „{name}“ gibt es schon.')
        if data.get('id') is None:
            amt_id = store.db.execute('INSERT INTO aemter(name,jahre,aktiv) VALUES(?,?,?)', (name, jahre, aktiv)).lastrowid
            store.audit(actor, 'Amt angelegt (Stammdaten)', {'amt_id': amt_id, 'name': name, 'jahre': jahre})
        else:
            amt_id = _id(data['id'], 'ein Amt')
            alt = store.db.execute('SELECT name,jahre,aktiv FROM aemter WHERE id=?', (amt_id,)).fetchone()
            if not alt:
                raise ValueError('Amt nicht gefunden.')
            store.db.execute('UPDATE aemter SET name=?,jahre=?,aktiv=? WHERE id=?', (name, jahre, aktiv, amt_id))
            store.audit(actor, 'Amt geändert (Stammdaten)', {'amt_id': amt_id, 'vorher': dict(alt), 'nachher': {'name': name, 'jahre': jahre, 'aktiv': aktiv}})
    return amt_id


def amt_loeschen(store, amt_id, actor):
    amt_id = _id(amt_id, 'ein Amt')
    with store.db:
        a = store.db.execute('SELECT name FROM aemter WHERE id=?', (amt_id,)).fetchone()
        if not a:
            raise ValueError('Amt nicht gefunden.')
        if store.db.execute('SELECT 1 FROM amtszeiten WHERE amt_id=?', (amt_id,)).fetchone():
            raise ValueError(f'„{a["name"]}“ ist Mitgliedern zugeordnet – stattdessen auf inaktiv setzen.')
        store.db.execute('DELETE FROM aemter WHERE id=?', (amt_id,))
        store.audit(actor, 'Amt gelöscht (Stammdaten)', {'amt_id': amt_id, 'name': a['name']})


# ---------------------------------------------------------------- Amtszeiten

SPALTEN = 'z.id,z.member_id,z.amt_id,a.name AS amt,z.von,z.bis,z.abschluss'


def amtszeiten(store, member_id):
    return store.rows(f'SELECT {SPALTEN} FROM amtszeiten z JOIN aemter a ON a.id=z.amt_id WHERE z.member_id=? ORDER BY z.von DESC,z.id DESC',
                      (member_id,))


def laufend(store):
    """Für die Gesamtdaten: Amtszeiten ohne Abschluss (laufend, künftig, abgelaufen und noch zu bestätigen) – je Mitglied."""
    return store.rows(f'SELECT {SPALTEN} FROM amtszeiten z JOIN aemter a ON a.id=z.amt_id WHERE z.abschluss IS NULL ORDER BY z.bis,z.id')


def _pruefen(store, data):
    member_id, amt_id = _id(data.get('member_id'), 'ein Mitglied'), _id(data.get('amt_id'), 'ein Amt')
    m = store.db.execute('SELECT id,number,joined,left_on FROM members WHERE id=?', (member_id,)).fetchone()
    amt = store.db.execute('SELECT id,name,jahre,aktiv FROM aemter WHERE id=?', (amt_id,)).fetchone()
    if not m:
        raise ValueError('Mitglied nicht gefunden.')
    if not amt:
        raise ValueError('Amt nicht gefunden.')
    von = _tag(data.get('von'), 'Gewählt am')
    bis = _tag(data.get('bis'), 'Amtsende', required=False) or plus_jahre(von, amt['jahre'])
    if bis < von:
        raise ValueError('Das Amtsende liegt vor dem Wahltag.')
    if von > plus_jahre(date.today().isoformat(), 2):
        raise ValueError('Gewählt am liegt zu weit in der Zukunft.')
    if m['left_on'] and von > m['left_on']:
        raise ValueError('Gewählt am liegt nach dem Austritt.')
    return m, amt, von, bis


def amtszeit_speichern(store, data, actor):
    """Amtszeit anlegen (ohne id) oder ändern. Neue nur mit aktivem Amt; „bis“ leer = „von“ plus übliche Amtszeit des Amts."""
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        m, amt, von, bis = _pruefen(store, data)
        if data.get('id') is None:
            if not amt['aktiv']:
                raise ValueError(f'„{amt["name"]}“ ist inaktiv und nicht mehr wählbar.')
            zid = store.db.execute('INSERT INTO amtszeiten(member_id,amt_id,von,bis) VALUES(?,?,?,?)', (m['id'], amt['id'], von, bis)).lastrowid
            store.audit(actor, 'Amt eingetragen', {'id': m['id'], 'number': m['number'], 'amt': amt['name'], 'von': von, 'bis': bis})
        else:
            zid = _id(data['id'], 'eine Amtszeit')
            alt = store.db.execute('SELECT member_id,amt_id,von,bis FROM amtszeiten WHERE id=?', (zid,)).fetchone()
            if not alt or alt['member_id'] != m['id']:
                raise ValueError('Amtszeit nicht gefunden.')
            store.db.execute('UPDATE amtszeiten SET amt_id=?,von=?,bis=? WHERE id=?', (amt['id'], von, bis, zid))
            store.audit(actor, 'Amtszeit geändert', {'id': m['id'], 'number': m['number'], 'amt': amt['name'],
                                                'vorher': {'von': alt['von'], 'bis': alt['bis']}, 'nachher': {'von': von, 'bis': bis}})
        zugang_aktualisieren(store.db)
    return zid


def amtszeit_loeschen(store, zid, actor):
    zid = _id(zid, 'eine Amtszeit')
    with store.db:
        z = store.db.execute(f'SELECT {SPALTEN},m.number FROM amtszeiten z JOIN aemter a ON a.id=z.amt_id JOIN members m ON m.id=z.member_id '
                             'WHERE z.id=?', (zid,)).fetchone()
        if not z:
            raise ValueError('Amtszeit nicht gefunden.')
        store.db.execute('DELETE FROM amtszeiten WHERE id=?', (zid,))
        store.audit(actor, 'Amtszeit gelöscht', {'id': z['member_id'], 'number': z['number'], 'amt': z['amt'], 'von': z['von'], 'bis': z['bis']})
        zugang_aktualisieren(store.db)


# ---------------------------------------------------------------- Altersgrenze und Amtsende

def alter_am(birth, day):
    b, d = date.fromisoformat(birth), date.fromisoformat(day)
    return d.year - b.year - ((d.month, d.day) < (b.month, b.day))


def mitgliedschaft_bis(birth, zeiten):
    """Satzung § 2 Abs. 1 Nr. 4 und Abs. 2: Ende der Mitgliedschaft wegen Alters – der Tag vor dem 35. Geburtstag, bei einem Amt an diesem Tag
    das Amtsende; schließt eine weitere Amtszeit lückenlos an (Wiederwahl), deren Ende. → (Tag, Amt oder None); None ohne Geburtsdatum."""
    if not birth:
        return None
    from auswertung import AGE_LIMIT
    b = date.fromisoformat(birth)
    try:
        ende = b.replace(year=b.year + AGE_LIMIT) - timedelta(days=1)
    except ValueError:                                          # 29. Februar
        ende = date(b.year + AGE_LIMIT, 2, 28)
    ende, amt = ende.isoformat(), None
    while True:
        weiter = [z for z in zeiten if z['von'] <= (date.fromisoformat(ende) + timedelta(days=1)).isoformat() and z['bis'] > ende]
        if not weiter:
            return ende, amt
        z = max(weiter, key=lambda z: z['bis'])
        ende, amt = z['bis'], z['amt']


def abgelaufen(store, heute=None):
    """Amtszeiten, deren Ende vorbei und noch nicht bestätigt ist – der Hinweis „Amtszeit abgelaufen“. Je Eintrag: ob die Person am
    Amtsende 35 oder älter war und kein weiteres Amt danach hat (dann bietet „Amt beendet“ den Austritt an)."""
    heute = heute or date.today().isoformat()
    from auswertung import AGE_LIMIT
    out = []
    for z in store.rows(f'SELECT {SPALTEN},a.jahre,m.name,m.number,m.birth,m.left_on FROM amtszeiten z JOIN aemter a ON a.id=z.amt_id '
                        'JOIN members m ON m.id=z.member_id WHERE z.abschluss IS NULL AND z.bis<? ORDER BY z.bis,m.name', (heute,)):
        weiteres = store.db.execute('SELECT 1 FROM amtszeiten WHERE member_id=? AND id!=? AND bis>?', (z['member_id'], z['id'], z['bis'])).fetchone()
        alt = bool(z['birth']) and alter_am(z['birth'], z['bis']) >= AGE_LIMIT
        out.append({**z, 'naechstes_von': z['bis'], 'naechstes_bis': plus_jahre(z['bis'], z['jahre']),
                    'austritt_vorschlag': alt and not weiteres and not z['left_on']})
    return out


def abschliessen(store, zid, ergebnis, actor, von=None, bis=None, austritt=False):
    """„Wiedergewählt“ (neue Amtszeit von–bis, bis leer = übliche Amtszeit) oder „Amt beendet“ (bei 35 oder älter auf Wunsch Austritt
    zum Amtsende, Satzung § 2 Abs. 2). Alles in einer Transaktion; danach Notizen wie beim Austritt bereinigen."""
    import mitglieder
    zid = _id(zid, 'eine Amtszeit')
    if ergebnis not in ('wiedergewaehlt', 'beendet'):
        raise ValueError('Bitte „Wiedergewählt“ oder „Amt beendet“ wählen.')
    heute = date.today().isoformat()
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        z = next((x for x in abgelaufen(store, heute) if x['id'] == zid), None)
        if not z:
            raise ValueError('Diese Amtszeit ist nicht (mehr) abgelaufen und offen – bitte neu laden.')
        store.db.execute('UPDATE amtszeiten SET abschluss=? WHERE id=?', (ergebnis, zid))
        if ergebnis == 'wiedergewaehlt':
            _, _, neu_von, neu_bis = _pruefen(store, {'member_id': z['member_id'], 'amt_id': z['amt_id'], 'von': von or z['naechstes_von'],
                                                      'bis': bis})
            store.db.execute('INSERT INTO amtszeiten(member_id,amt_id,von,bis) VALUES(?,?,?,?)', (z['member_id'], z['amt_id'], neu_von, neu_bis))
            store.audit(actor, 'Amt eingetragen', {'id': z['member_id'], 'number': z['number'], 'amt': z['amt'], 'von': neu_von, 'bis': neu_bis,
                                                   'wiederwahl': True})
        else:
            store.audit(actor, 'Amt beendet', {'id': z['member_id'], 'number': z['number'], 'amt': z['amt'], 'bis': z['bis']})
            if austritt is True:
                if not z['austritt_vorschlag']:
                    raise ValueError('Austritt nur bei 35 oder älter am Amtsende, ohne weiteres Amt und ohne eingetragenen Austritt.')
                m = store.db.execute('SELECT id,number,joined,left_on,left_reason FROM members WHERE id=?', (z['member_id'],)).fetchone()
                mitglieder.austritt_schreiben(store, m, z['bis'], AUSTRITTSGRUND, actor, grund='Amt beendet')
        zugang_aktualisieren(store.db)
    mitglieder.notizen_bereinigen(store)


# ---------------------------------------------------------------- Zugang

def zugang_aktualisieren(db):
    """users.amt_bis verknüpfter Zugänge = Ende der letzten Amtszeit des Mitglieds (ohne Amtszeit gesperrt); nicht verknüpft: NULL.
    Nach jeder Änderung an Amtszeiten, Verknüpfungen, beim Löschen und Zusammenführen von Mitgliedern aufrufen – ohne eigenes Commit."""
    db.execute('UPDATE users SET amt_bis=CASE WHEN mitglied_id IS NULL THEN NULL ELSE '
               f"COALESCE((SELECT MAX(bis) FROM amtszeiten WHERE member_id=users.mitglied_id),'{KEIN_AMT}') END")
