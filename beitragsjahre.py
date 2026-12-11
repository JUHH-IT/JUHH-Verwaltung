"""Beitragsrechnungen über mehrere Jahre, gebucht bei Zahlung und je Jahr abgegrenzt (ab 0.73, REGELN Nr. 48).

Wünsche Lennert Gust 11.12.2026: „die beträge für 2027 müssen ja jahresweise abgegrenzt werden“; „so das ich die für 26 und 27
zusammen rausschicken kann und das Programm es aber hinterher bei dem Buchen versteht das es für beide Jahre ist“; im Haushalt
Soll (theoretisch verfügbar, abzüglich einer Ausfallquote) und Ist (was kommt). Entscheidungen per Auswahl: eine Rechnung für
mehrere Jahre; Vorauszahlungen zählen im Beitragsjahr; Beitragsrechnungen erst bei Zahlung buchen.

- Eine Beitragsrechnung hat je Beitragsjahr eine Zeile (`lines.year`); ältere Rechnungen kennen nur `invoices.year`.
- Neue Beitragsrechnungen (Abbild `buchung` = ZAHLUNG) bucht das Hauptbuch erst bei Zahlung: der Anteil eines Jahres bis zum
  Zahlungsjahr auf 8100, der Anteil eines späteren Jahres auf 2325 (passive Rechnungsabgrenzung) und am 1. Januar jenes Jahres
  auf 8100 (Haushaltsjahr = Beitragsjahr). Ältere Beitragsrechnungen (Forderung 1500 an 8100 beim Erstellen) bleiben so.
- Eine Zahlung deckt die Jahre der Rechnung vom ältesten an, eine Rücklastschrift nimmt vom jüngsten gedeckten zurück. Die
  Aufteilung steht fest in `payment_years` (je Umsatz, Rechnung und Jahr: Betrag und Buchungszeile) – ein späteres Storno einer
  anderen Zahlung verschiebt sie nicht.
- Gelesen wird über JAHRE (Rechnung → Jahr, Betrag) und ZAHLUNGEN (Zahlung → Jahr, Betrag; ohne Aufteilung das Jahr der Rechnung).
- Stornierte Beitragsrechnungen belegen kein Jahr (ab 0.74, REGELN Nr. 49): der Beitragslauf rechnet das Jahr neu ab. Weil
  `invoices` UNIQUE(member_id,year,kind) auch für stornierte gilt, gibt `freigeben` vor der neuen Rechnung den Platz der alten frei –
  ihr Jahr steht danach in `invoices.released_year` (additiv statt Umbau der Tabelle).
"""
import json

ABGRENZUNG = '2325'   # Passive Posten der Rechnungsabgrenzung (CDU-Kontenrahmen)
BEITRAG = '8100'
ZAHLUNG = 'zahlung'   # Abbild `buchung` neuer Beitragsrechnungen: im Hauptbuch erst bei Zahlung
MAX_JAHRE = 3         # Jahre in einem Beitragslauf (Vorjahr, laufendes, Folgejahr)

# Beitragsrechnung je Jahr: ab 0.73 die Zeilen mit Beitragsjahr, ältere Rechnungen mit ihrem Gesamtbetrag im Jahr der Rechnung
JAHRE = ("(SELECT i.id invoice_id,l.year year,SUM(l.amount) amount FROM invoices i JOIN lines l ON l.invoice_id=i.id "
         "WHERE i.kind='dues' AND l.year IS NOT NULL GROUP BY i.id,l.year UNION ALL "
         "SELECT i.id,COALESCE(i.year,i.released_year),i.total FROM invoices i WHERE i.kind='dues' AND COALESCE(i.year,i.released_year) IS NOT NULL "
         "AND NOT EXISTS (SELECT 1 FROM lines l WHERE l.invoice_id=i.id AND l.year IS NOT NULL))")
# Zahlungen auf Beitragsrechnungen je Beitragsjahr (vor 0.73 ohne Aufteilung: Jahr der Rechnung)
ZAHLUNGEN = ("(SELECT p.id payment_id,p.bank_id,p.invoice_id,COALESCE(y.year,i.year) year,COALESCE(y.amount,p.amount) amount FROM payments p "
             "JOIN invoices i ON i.id=p.invoice_id LEFT JOIN payment_years y ON y.bank_id=p.bank_id AND y.invoice_id=p.invoice_id "
             "WHERE i.kind='dues')")


def init(db):
    if 'year' not in {r[1] for r in db.execute('PRAGMA table_info(lines)')}:
        db.execute('ALTER TABLE lines ADD COLUMN year INTEGER')   # additiv: Beitragsjahr der Zeile (nur Beitragsrechnungen ab 0.73)
    if 'released_year' not in {r[1] for r in db.execute('PRAGMA table_info(invoices)')}:
        db.execute('ALTER TABLE invoices ADD COLUMN released_year INTEGER')   # additiv: Jahr einer stornierten, neu abgerechneten Rechnung (0.74)
    db.executescript('''
    CREATE TABLE IF NOT EXISTS payment_years(bank_id INTEGER NOT NULL REFERENCES bank(id),invoice_id INTEGER NOT NULL REFERENCES invoices(id),
        year INTEGER NOT NULL,amount INTEGER NOT NULL CHECK(amount!=0),entry_id INTEGER REFERENCES entries(id),PRIMARY KEY(bank_id,invoice_id,year));
    CREATE INDEX IF NOT EXISTS payment_years_entry ON payment_years(entry_id);
    ''')
    db.commit()


def bei_zahlung(inv):
    """Beitragsrechnung, die das Hauptbuch erst bei Zahlung bucht (ab 0.73)."""
    snap = inv['snap'] if 'snap' in inv.keys() else json.loads(inv['snapshot'])
    return inv['kind'] == 'dues' and snap.get('buchung') == ZAHLUNG


def jahre(inv):
    """Beitragsjahre einer Rechnung (aus den Zeilen, sonst das Jahr der Rechnung), aufsteigend."""
    found = sorted({l['year'] for l in inv.get('lines') or [] if l.get('year')})
    alt = inv.get('year') or inv.get('released_year')
    return found or ([alt] if alt else [])


def text(inv):
    """Beitragsjahre für PDF, E-Mail und Verwendungszweck: „2027“ bzw. „2026/2027“."""
    return '/'.join(str(y) for y in jahre(inv))


def vergeben(store, member_id=None):
    """Schon berechnete Beitragsjahre je Mitglied: {Mitglied: {Jahr: Nummer}}. Stornierte zählen nicht (ab 0.74) – der Beitragslauf
    rechnet ihr Jahr neu ab; ein danach festgelegtes Soll gilt auch dort (`Store.dues_for_invoice`, 0 € = keine Rechnung)."""
    out = {}
    sql = (f"SELECT i.member_id,j.year,i.number FROM {JAHRE} j JOIN invoices i ON i.id=j.invoice_id "
           "WHERE i.member_id IS NOT NULL AND i.status!='cancelled'")
    for r in store.db.execute(sql + (' AND i.member_id=?' if member_id is not None else ''), (int(member_id),) if member_id is not None else ()):
        out.setdefault(r[0], {})[r[1]] = r[2]
    return out


def freigeben(store, member_id, year, actor):
    """Vor einer neuen Beitragsrechnung (in derselben Schreibtransaktion): eine stornierte Rechnung desselben Mitglieds und Jahres gibt
    ihren Platz in UNIQUE(member_id,year,kind) frei, ihr Jahr wandert nach `released_year`. Inhalt und Nummer bleiben. → alte Nummer oder None."""
    alt = store.db.execute("SELECT id,number FROM invoices WHERE member_id=? AND year=? AND kind='dues' AND status='cancelled'",
                           (int(member_id), int(year))).fetchone()
    if not alt:
        return None
    store.db.execute('UPDATE invoices SET released_year=year,year=NULL WHERE id=?', (alt['id'],))
    store.audit(actor, 'Stornierte Beitragsrechnung neu abgerechnet', {'id': alt['id'], 'number': alt['number'], 'year': int(year)})
    return alt['number']


def teile(store, invoice_id):
    """Beträge einer Beitragsrechnung je Jahr, aufsteigend: [(Jahr, Betrag)]."""
    return [(r[0], r[1]) for r in store.db.execute(f'SELECT year,amount FROM {JAHRE} WHERE invoice_id=? ORDER BY year', (int(invoice_id),)) if r[1]]


def verteilen(teile, gedeckt, betrag):
    """Zahlung (betrag > 0) bzw. Rücklastschrift (< 0) auf die Jahre einer Rechnung verteilen: teile = [(Jahr, Betrag)] aufsteigend,
    gedeckt = {Jahr: bisher gezahlt}. Zahlungen füllen das älteste offene Jahr zuerst, Rücklastschriften nehmen vom jüngsten
    gedeckten zuerst zurück. → [(Jahr, Anteil)] aufsteigend, ohne Nullen."""
    out, rest = [], betrag
    for jahr, soll in (teile if betrag > 0 else reversed(teile)):
        hat = gedeckt.get(jahr, 0)
        anteil = min(soll - hat, rest) if rest > 0 else -min(hat, -rest)
        if anteil:
            out.append((jahr, anteil))
            rest -= anteil
        if not rest:
            break
    if rest:
        raise ValueError('Zahlung passt nicht zu den offenen Beträgen der Rechnung je Jahr.')
    return sorted(out)


def zeilen(store, inv, bank, betrag):
    """Buchungszeilen einer Zahlung auf eine Beitragsrechnung (im Bankumsatz, vor Store.journal): je Beitragsjahr eine Zeile –
    ältere Rechnungen auf 1500, neue auf 8100 bzw. für ein späteres Jahr auf 2325. Die Zahlung steht schon in `payments`."""
    import haushalt
    gedeckt = dict(store.db.execute('SELECT year,SUM(amount) FROM payment_years WHERE invoice_id=? GROUP BY year', (inv['id'],)).fetchall())
    alt = store.db.execute('SELECT COALESCE(SUM(p.amount),0) FROM payments p WHERE p.invoice_id=? AND p.bank_id!=? AND NOT EXISTS '
                           '(SELECT 1 FROM payment_years y WHERE y.bank_id=p.bank_id AND y.invoice_id=p.invoice_id)', (inv['id'], bank['id'])).fetchone()[0]
    if alt:   # Zahlungen vor 0.73 ohne Aufteilung zählen für das Jahr der Rechnung
        gedeckt[inv['year']] = gedeckt.get(inv['year'], 0) + alt
    neu, zahljahr, out = bei_zahlung(inv), int(bank['booked'][:4]), []
    for jahr, anteil in verteilen(teile(store, inv['id']), gedeckt, betrag):
        if not neu:
            konto, titel = '1500', inv['number']
        elif jahr > zahljahr:
            konto, titel = ABGRENZUNG, ''
        else:
            konto, titel = BEITRAG, haushalt.default_title(BEITRAG)
        out.append({'account': konto, 'kv': inv['kv'], 'debit': max(-anteil, 0), 'credit': max(anteil, 0), 'title': titel,
                    'beitragsjahr': {'bank_id': bank['id'], 'invoice_id': inv['id'], 'number': inv['number'], 'year': jahr, 'amount': anteil}})
    return out


def festhalten(store, entries, quelle):
    """Nach Store.journal: Aufteilung je Jahr festhalten und Abgrenzungen zum 1. Januar ihres Beitragsjahres auflösen."""
    import haushalt
    for e in entries:
        x = e.get('beitragsjahr')
        if not x:
            continue
        store.db.execute('INSERT INTO payment_years(bank_id,invoice_id,year,amount,entry_id) VALUES(?,?,?,?,?)',
                         (x['bank_id'], x['invoice_id'], x['year'], x['amount'], e['entry_id']))
        if e['account'] == ABGRENZUNG:
            a, kv = x['amount'], e['kv']
            store.journal(f"{x['year']}-01-01", f"Auflösung Abgrenzung {x['number']} (Beitrag {x['year']})",
                          f"abgrenzung:{quelle}:{x['invoice_id']}:{x['year']}",
                          [{'account': ABGRENZUNG, 'kv': kv, 'debit': max(a, 0), 'credit': max(-a, 0), 'title': ''},
                           {'account': BEITRAG, 'kv': kv, 'debit': max(-a, 0), 'credit': max(a, 0), 'title': haushalt.default_title(BEITRAG)}],
                          year=x['year'])


def stornieren(store, quellen):
    """Storno eines Bankumsatzes: dessen Auflösungen gegenbuchen – am selben Tag und im selben Haushaltsjahr (heben sich dort auf)."""
    for quelle in quellen:
        for j in store.rows("SELECT * FROM journals WHERE source LIKE ? AND source NOT LIKE '%/storno' AND id NOT IN "
                            "(SELECT reversal_of FROM journals WHERE reversal_of IS NOT NULL)", (f'abgrenzung:{quelle}:%',)):
            back = store.rows('SELECT account,kv,credit debit,debit credit,title FROM entries WHERE journal_id=?', (j['id'],))
            store.journal(j['day'], 'Storno ' + j['description'], j['source'] + '/storno', back, j['id'], year=j['year'])
