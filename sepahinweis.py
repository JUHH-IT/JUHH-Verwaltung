"""Hinweis-E-Mail an alle Lastschriftzahler (ab 0.77, REGELN Nr. 52).

Wunsch Lennert Gust 11.12.2026: an alle Mitglieder, bei denen per Lastschrift eingezogen wird, eine E-Mail, die auf den Einzug
hinweist, ankündigt, dass es in Kürze neue SEPA-Mandate gibt und die alten keine Gültigkeit mehr haben, um die korrekte
Kontoverbindung bittet und darum, sich zu melden, wenn eine Lastschrift fälschlich hinterlegt ist (dann reguläre Rechnung).

- Empfänger: aktive Mitglieder (nicht ausgetreten), deren Zahlungsart laut Einstellungen → Beiträge SEPA-Lastschrift ist.
- Text aus den Vorlagen (`tpl_sepa_hinweis_subject`/`_body`, Einstellungen → E-Mail-Vorlagen); {konto} = hinterlegte IBAN gekürzt
  (Mandat im Programm, sonst Bankverbindung am Mitglied).
- Versand über den bestehenden Versandauftrag (`versand.start(..., kind=KIND)`): Hintergrund, Pause, Notfallstopp, Abbruch bei
  Konto- oder Verbindungsfehlern. Jede Nachricht steht in `member_mailings`; wer sie schon bekommen hat (oder unklar zugestellt),
  bekommt sie nur auf ausdrücklichen Wunsch erneut.
"""
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from html import escape

import lastschrift
import stammdaten

KIND = 'sepa_hinweis'


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS member_mailings(id INTEGER PRIMARY KEY,member_id INTEGER NOT NULL REFERENCES members(id),kind TEXT NOT NULL,
        time TEXT NOT NULL,recipient TEXT NOT NULL,subject TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('sent','failed','unknown')),
        error TEXT,message_id TEXT,actor TEXT);
    CREATE INDEX IF NOT EXISTS member_mailings_member ON member_mailings(member_id,kind);
    ''')
    db.commit()


KONTO_FEHLT = 'keine Kontoverbindung'
# {kontohinweis}: mit Konto prüfen lassen; ohne Konto an den Wunsch erinnern, am Lastschriftverfahren teilzunehmen (Wunsch Lennert Gust 11.12.2026)
KONTOHINWEIS = ('Bitte prüfe deine Kontoverbindung: Bei uns ist {konto} hinterlegt. Ist sie nicht (mehr) richtig, antworte bitte auf diese '
                'E-Mail und teile uns deine korrekte IBAN und den Namen des Kontoinhabers mit.')
KONTOHINWEIS_FEHLT = ('Bei uns ist noch keine Kontoverbindung hinterlegt, du hattest aber den Wunsch angegeben, am SEPA-Lastschriftverfahren '
                      'teilzunehmen. Bitte antworte auf diese E-Mail und teile uns deine IBAN und den Namen des Kontoinhabers mit.')


def _konto(store, m):
    mandat = lastschrift.active_mandate(store, m['id'])
    iban = (mandat['iban'] if mandat else None) or m['iban']
    return lastschrift.masked(iban) if iban else KONTO_FEHLT


def empfaenger(store, ids=None, resend=False, today=None):
    """Aktive Lastschriftzahler mit Versandstand, nach Namen: [{id, number, name, to, konto, last, reason}];
    reason None = die E-Mail kann jetzt raus. ids grenzt auf diese Mitglieder ein."""
    from datetime import date
    cfg, today = store.config(), today or date.today().isoformat()
    last = {}
    for r in store.rows('SELECT member_id,status,time FROM member_mailings WHERE kind=? ORDER BY id', (KIND,)):
        if r['status'] != 'failed' or r['member_id'] not in last:   # zählt: zuletzt versendet bzw. unklar, sonst der Fehlversuch
            last[r['member_id']] = {'status': r['status'], 'time': r['time']}
    out = []
    for m in store.rows('SELECT * FROM members ORDER BY name'):
        if (m['left_on'] and m['left_on'] <= today) or stammdaten.zahlweg(cfg, m['payment_method']) != 'sepa':
            continue
        if ids is not None and m['id'] not in ids:
            continue
        stand, to = last.get(m['id']), (m['email'] or '').strip()
        reason = ('keine E-Mail' if not to else
                  None if resend or not stand or stand['status'] == 'failed' else
                  'schon versendet' if stand['status'] == 'sent' else 'Zustellung unklar')
        out.append({'id': m['id'], 'number': m['number'], 'name': m['name'], 'first_name': m['first_name'], 'to': to,
                    'konto': _konto(store, m), 'last': stand, 'reason': reason})
    return out


def texts(cfg, item, test=False):
    """Betreff und Text für ein Mitglied aus den Vorlagen."""
    values = {'vorname': item.get('first_name') or (item['name'] or '').split(' ')[0], 'name': item['name'],
              'mitgliedsnummer': item['number'], 'konto': item['konto'], 'absender': cfg.get('mail_from_name') or cfg.get('issuer', ''),
              'kontohinweis': KONTOHINWEIS_FEHLT if item['konto'] == KONTO_FEHLT else KONTOHINWEIS.replace('{konto}', item['konto'])}
    subject = ' '.join(stammdaten.fill(cfg['tpl_sepa_hinweis_subject'], values).split())
    body = stammdaten.fill(cfg['tpl_sepa_hinweis_body'], values).replace('\r\n', '\n').strip()
    if test:
        subject = '[TEST] ' + subject
        body = 'Testnachricht – so sieht die E-Mail für das Mitglied aus. Sie wurde nur an dich gesendet.\n\n' + body
    return subject, body


def _html(cfg, body):
    import versand
    paragraphs = ''.join(f'<p style="margin:0 0 16px">{"<br>".join(escape(line) for line in block.splitlines())}</p>'
                         for block in body.split('\n\n') if block.strip())
    address = ' · '.join([cfg.get('issuer', '')] + [l.strip() for l in cfg.get('issuer_address', '').splitlines() if l.strip()])
    return (f'<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"></head>{versand.BODY}'
            f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f3f5f8"><tr><td align="center" style="padding:32px 12px">'
            f'<table role="presentation" width="600" cellspacing="0" cellpadding="0" style="max-width:600px;width:100%;background:#ffffff;'
            f'border:1px solid {versand.LINE};border-radius:10px;font-family:{versand.SANS};color:{versand.INK}">'
            f'<tr><td style="padding:36px 32px 8px;font-size:15px;line-height:24px">{paragraphs}</td></tr>'
            f'<tr><td style="padding:0 32px 28px"><div style="border-top:2px solid {versand.NAVY};padding-top:18px;font-size:12px;line-height:18px;'
            f'color:{versand.MUTED}">{escape(address)}</div></td></tr></table></td></tr></table></body></html>')


def message(cfg, item, to, test=False):
    if not cfg.get('mail_from'):
        raise ValueError('Absenderadresse in den Stammdaten (E-Mail-Versand) hinterlegen.')
    subject, body = texts(cfg, item, test)
    clean = lambda t: ' '.join(str(t or '').split())
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = formataddr((clean(cfg.get('mail_from_name')), cfg['mail_from']))
    msg['To'] = formataddr(('' if test else clean(item['name']), to))
    if cfg.get('mail_reply_to'):
        msg['Reply-To'] = cfg['mail_reply_to']
    if cfg.get('mail_bcc') and not test:
        msg['Bcc'] = cfg['mail_bcc']
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain=cfg['mail_from'].rsplit('@', 1)[1])
    msg.set_content(body + '\n')
    msg.add_alternative(_html(cfg, body), subtype='html')
    return msg


def send_test(store):
    """Die E-Mail des ersten Empfängers als Test an die eigene Absenderadresse."""
    import versand
    cfg, items = store.config(), empfaenger(store, resend=True)
    if not items:
        raise ValueError('Es gibt keine Lastschriftzahler (Zahlungsart SEPA-Lastschrift unter Einstellungen → Beiträge).')
    try:
        versand.send_one(cfg, message(cfg, items[0], cfg['mail_from'], test=True))
    except Exception as e:
        raise ValueError(versand.friendly(e))
    return cfg['mail_from']


def log(store, member_id, to, subject, outcome, error, message_id, actor):
    from datetime import datetime
    with store.db:
        store.db.execute('INSERT INTO member_mailings(member_id,kind,time,recipient,subject,status,error,message_id,actor) VALUES(?,?,?,?,?,?,?,?,?)',
                         (member_id, KIND, datetime.now().isoformat(timespec='seconds'), to, subject, outcome, error, message_id, actor))
