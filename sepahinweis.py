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
import re
from datetime import date
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from html import escape

import lastschrift
import rechnung_pdf
import stammdaten
from formate import euro, german_date

KIND = 'sepa_hinweis'


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS member_mailings(id INTEGER PRIMARY KEY,member_id INTEGER NOT NULL REFERENCES members(id),kind TEXT NOT NULL,
        time TEXT NOT NULL,recipient TEXT NOT NULL,subject TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('sent','failed','unknown')),
        error TEXT,message_id TEXT,actor TEXT);
    CREATE INDEX IF NOT EXISTS member_mailings_member ON member_mailings(member_id,kind);
    ''')
    db.commit()


KONTO_FEHLT = 'noch keine hinterlegt'
# {kontohinweis}: mit Konto prüfen lassen; ohne Konto an den Wunsch erinnern, am Lastschriftverfahren teilzunehmen (Wunsch Lennert Gust 11.12.2026)
KONTOHINWEIS = ('Bitte prüfe die oben genannte Kontoverbindung. Ist sie nicht (mehr) richtig, antworte bitte auf diese E-Mail und teile '
                'uns deine korrekte IBAN und den Namen des Kontoinhabers mit.')
KONTOHINWEIS_FEHLT = ('Bei uns ist noch keine Kontoverbindung hinterlegt, du hattest aber den Wunsch angegeben, am SEPA-Lastschriftverfahren '
                      'teilzunehmen. Bitte antworte auf diese E-Mail und teile uns deine IBAN und den Namen des Kontoinhabers mit.')
ANGABEN = '{angaben}'   # Stelle der Angaben (Mitglied, Konto, Beitrag) im Text; als eigener Absatz bzw. Kasten


def _konto(store, m):
    mandat = lastschrift.active_mandate(store, m['id'])
    iban = (mandat['iban'] if mandat else None) or m['iban']
    return lastschrift.masked(iban) if iban else KONTO_FEHLT


def _beitrag(store, cfg, m, jahre):
    """Jahresbeitrag wie im Beitragslauf (festgelegtes Soll vor Staffel) für dieses und das nächste Jahr, als Text."""
    werte = []
    for jahr in jahre:
        try:
            r = store.dues_for_invoice(m, jahr, cfg)
        except (ValueError, TypeError):   # z. B. Geburtsdatum fehlt: die Staffel rechnet nicht
            return 'wird noch geklärt'
        werte.append(r['amount'] if r else 0)
    if len(set(werte)) == 1:
        return f'{euro(werte[0])} im Jahr' if werte[0] else 'kein Beitrag'
    return ' · '.join(f'{jahr}: {euro(w)}' for jahr, w in zip(jahre, werte))


def empfaenger(store, ids=None, resend=False, today=None):
    """Aktive Lastschriftzahler mit Versandstand, nach Namen: [{id, number, name, to, konto, beitrag, last, reason}];
    reason None = die E-Mail kann jetzt raus. ids grenzt auf diese Mitglieder ein."""
    cfg, today = store.config(), today or date.today().isoformat()
    jahre = [int(today[:4]), int(today[:4]) + 1]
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
                    'konto': _konto(store, m), 'beitrag': _beitrag(store, cfg, m, jahre), 'last': stand, 'reason': reason})
    return out


def angaben(item):
    """Die Angaben als eigener Absatz: [(Bezeichnung, Wert)]."""
    return [('Mitglied', item['name']), ('Mitgliedsnummer', item['number']), ('Zahlungsart', 'SEPA-Lastschrift'),
            ('Kontoverbindung', item['konto']), ('Mitgliedsbeitrag', item.get('beitrag') or '')]


def _vorlage(cfg, item, test=False):
    """Betreff und Text mit der Marke ANGABEN (noch nicht ersetzt)."""
    values = {'vorname': item.get('first_name') or (item['name'] or '').split(' ')[0], 'name': item['name'],
              'mitgliedsnummer': item['number'], 'konto': item['konto'], 'absender': cfg.get('mail_from_name') or cfg.get('issuer', ''),
              'kontohinweis': KONTOHINWEIS_FEHLT if item['konto'] == KONTO_FEHLT else KONTOHINWEIS}
    subject = ' '.join(stammdaten.fill(cfg['tpl_sepa_hinweis_subject'], values).split())
    body = stammdaten.fill(cfg['tpl_sepa_hinweis_body'], values).replace('\r\n', '\n').strip()
    if test:
        subject = '[TEST] ' + subject
        body = 'Testnachricht – so sieht die E-Mail für das Mitglied aus. Sie wurde nur an dich gesendet.\n\n' + body
    return subject, body


def texts(cfg, item, test=False):
    """Betreff und Text (reiner Text) für ein Mitglied – die Angaben als eigener Absatz an der Stelle von {angaben}."""
    subject, body = _vorlage(cfg, item, test)
    block = '\n'.join(f'{k}: {v}' for k, v in angaben(item))
    return subject, body.replace(ANGABEN, block)


def _ort_datum(cfg, today=None):
    """„Hamburg, 11.12.2026“ – Ort aus der letzten Zeile der Anschrift des Ausstellers (PLZ Ort)."""
    zeilen = [l.strip() for l in cfg.get('issuer_address', '').splitlines() if l.strip()]
    ort = re.match(r'\d{5}\s+(.+)', zeilen[-1]) if zeilen else None
    tag = german_date(today or date.today().isoformat())
    return f'{ort.group(1)}, {tag}' if ort else tag


def html(cfg, item, logo='', test=False):
    """Die E-Mail in Briefform (Wunsch Lennert Gust 11.12.2026): Logo und Absender oben, Ort und Datum, Betreff, Text, die Angaben als
    eigener Kasten, unten Anschrift und Kontakt. `logo` = Bildquelle (Nachricht `cid:`, Vorschau `data:`), leer = ohne Logo."""
    import versand
    subject, body = _vorlage(cfg, item, test)
    absatz = lambda teil: ''.join(f'<p style="margin:0 0 16px">{"<br>".join(escape(l) for l in block.splitlines())}</p>'
                                  for block in teil.split('\n\n') if block.strip())
    rows = ''.join(
        f'<tr><td valign="top" style="padding:9px 16px 9px 0;{"border-top:1px solid " + versand.LINE + ";" if i else ""}color:{versand.MUTED};'
        f'font-size:13px;line-height:20px;white-space:nowrap">{escape(k)}</td><td valign="top" style="padding:9px 0;'
        f'{"border-top:1px solid " + versand.LINE + ";" if i else ""}font-size:14px;line-height:20px;color:{versand.INK}">'
        f"{escape(v.replace(' ', chr(160)) if k == 'Kontoverbindung' else v)}</td></tr>" for i, (k, v) in enumerate(angaben(item)))
    kasten = (f'<table role="presentation" cellspacing="0" cellpadding="0" width="100%" style="margin:4px 0 20px;background:#f6f8fb;'
              f'border:1px solid {versand.LINE};border-radius:8px"><tr><td style="padding:6px 20px"><table role="presentation" cellspacing="0" '
              f'cellpadding="0" width="100%">{rows}</table></td></tr></table>')
    vor, _, nach = body.partition(ANGABEN)
    text = absatz(vor) + (kasten + absatz(nach) if ANGABEN in body else '')
    anschrift = ' · '.join([cfg.get('issuer', '')] + [l.strip() for l in cfg.get('issuer_address', '').splitlines() if l.strip()])
    kontakt = ' · '.join(v for v in (cfg.get('contact_email'), cfg.get('website')) if v)
    bild = (f'<img src="{escape(logo)}" width="150" alt="{escape(cfg.get("issuer") or "Logo")}" style="display:block;width:150px;height:auto;border:0">'
            if logo else '')
    return f'''<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light"></head>
{versand.BODY}
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f3f5f8"><tr><td align="center" style="padding:32px 12px">
<table role="presentation" width="600" cellspacing="0" cellpadding="0" style="max-width:600px;width:100%;background:#ffffff;border:1px solid {versand.LINE};border-radius:10px;font-family:{versand.SANS};color:{versand.INK}">
<tr><td style="padding:32px 32px 0"><table role="presentation" width="100%" cellspacing="0" cellpadding="0"><tr>
<td valign="bottom" style="font-size:11px;line-height:16px;color:{versand.MUTED}">{escape(anschrift)}</td>
<td align="right" valign="top" width="160">{bild}</td></tr></table></td></tr>
<tr><td style="padding:28px 32px 0;font-size:13px;color:{versand.MUTED};text-align:right">{escape(_ort_datum(cfg))}</td></tr>
<tr><td style="padding:16px 32px 8px;font-size:15px;line-height:24px">
<p style="margin:0 0 20px;font-size:16px;font-weight:600;color:{versand.NAVY}">{escape(subject)}</p>{text}</td></tr>
<tr><td style="padding:0 32px 28px"><div style="border-top:2px solid {versand.NAVY};padding-top:18px;font-size:12px;line-height:18px;color:{versand.MUTED}">{escape(anschrift)}{'<br>' + escape(kontakt) if kontakt else ''}</div></td></tr>
</table></td></tr></table></body></html>'''


def message(cfg, item, to, test=False):
    if not cfg.get('mail_from'):
        raise ValueError('Absenderadresse in den Stammdaten (E-Mail-Versand) hinterlegen.')
    subject, body = texts(cfg, item, test)
    clean = lambda t: ' '.join(str(t or '').split())
    domain = cfg['mail_from'].rsplit('@', 1)[1]
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = formataddr((clean(cfg.get('mail_from_name')), cfg['mail_from']))
    msg['To'] = formataddr(('' if test else clean(item['name']), to))
    if cfg.get('mail_reply_to'):
        msg['Reply-To'] = cfg['mail_reply_to']
    if cfg.get('mail_bcc') and not test:
        msg['Bcc'] = cfg['mail_bcc']
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain=domain)
    msg.set_content(body + '\n')
    cid = make_msgid('logo', domain=domain)
    logo = rechnung_pdf.LOGO.exists()
    msg.add_alternative(html(cfg, item, 'cid:' + cid[1:-1] if logo else '', test), subtype='html')
    if logo:   # Logo steckt in der Nachricht (multipart/related, kein Anhang) – nichts wird aus dem Internet geladen
        msg.get_payload()[1].add_related(rechnung_pdf.LOGO.read_bytes(), 'image', 'png', cid=cid, disposition='inline', filename='logo.png')
    return msg


def vorschau(store, member_id):
    """HTML-Seite für die Vorschau im Programm (Logo als data:, wie app.mail_preview_page)."""
    import base64
    items = empfaenger(store, [int(member_id)], resend=True)
    if not items:
        raise ValueError('Dieses Mitglied zahlt nicht per Lastschrift.')
    logo = 'data:image/png;base64,' + base64.b64encode(rechnung_pdf.LOGO.read_bytes()).decode() if rechnung_pdf.LOGO.exists() else ''
    return html(store.config(), items[0], logo)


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
