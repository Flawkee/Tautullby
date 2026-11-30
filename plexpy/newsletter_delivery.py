"""Recipient-scoped newsletter delivery and durable subscription preferences."""

from html import escape
import re
import secrets
from ipaddress import ip_address
from urllib.parse import urlencode, urlsplit

import plexpy
from plexpy import database, helpers, logger, notifiers, users


_ADDRESS = re.compile(r'[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+')
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
_TOKEN_LIFETIME = 30 * 24 * 60 * 60


def create_tables(cursor):
    cursor.execute(
        "CREATE TABLE IF NOT EXISTS newsletter_recipients ("
        "email TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE, all_disabled INTEGER NOT NULL DEFAULT 0)"
    )
    cursor.execute("SAVEPOINT newsletter_token_upgrade")
    existing = cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'newsletter_preference_tokens'"
    ).fetchone()
    cursor.execute(
        "CREATE TABLE IF NOT EXISTS newsletter_preference_tokens ("
        "token TEXT PRIMARY KEY, email TEXT NOT NULL REFERENCES newsletter_recipients(email) ON DELETE CASCADE, "
        "expires_at INTEGER NOT NULL)"
    )
    if not existing:
        # Previously issued links had no timestamp. Give them one grace period on upgrade.
        cursor.execute(
            "INSERT INTO newsletter_preference_tokens (token, email, expires_at) "
            "SELECT token, email, ? FROM newsletter_recipients",
            [helpers.timestamp() + _TOKEN_LIFETIME],
        )
    cursor.execute("CREATE INDEX IF NOT EXISTS newsletter_token_expiry ON newsletter_preference_tokens(expires_at)")
    cursor.execute("RELEASE SAVEPOINT newsletter_token_upgrade")
    cursor.execute(
        "CREATE TABLE IF NOT EXISTS newsletter_preferences ("
        "email TEXT NOT NULL, newsletter_id INTEGER NOT NULL, subscribed INTEGER NOT NULL, "
        "PRIMARY KEY (email, newsletter_id))"
    )
    cursor.execute(
        "CREATE TABLE IF NOT EXISTS newsletter_deliveries ("
        "newsletter_id INTEGER NOT NULL, email TEXT NOT NULL, period_start INTEGER NOT NULL, "
        "message_id TEXT NOT NULL, success INTEGER NOT NULL DEFAULT 0, "
        "PRIMARY KEY (newsletter_id, email, period_start))"
    )
    cursor.execute(
        "CREATE TABLE IF NOT EXISTS newsletter_seen_episodes ("
        "user_id INTEGER NOT NULL, episode_id TEXT NOT NULL, PRIMARY KEY (user_id, episode_id))"
    )


def address(value):
    value = str(value or '').strip().casefold()
    return value if _ADDRESS.fullmatch(value) else None


def email_settings(config):
    if config.get('notifier_id'):
        notifier = notifiers.get_notifier_config(config['notifier_id'], load_config_options=False)
        return notifier['config'].copy() if notifier and notifier['agent_name'] == 'email' else None
    return config.copy()


def configured_addresses(settings):
    if not settings:
        return []
    return list(dict.fromkeys(mail for field in ('to', 'cc', 'bcc')
                              for value in settings.get(field, [])
                              if (mail := address(value))))


def image_base(preview=False):
    if preview:
        return 'image/'
    service = helpers.get_img_service(include_self=True, include_inline=True)
    if service != 'self-hosted' and (service or not plexpy.CONFIG.NEWSLETTER_SELF_HOSTED):
        return ''
    base = helpers.public_base_url()
    if not base:
        return ''
    host = urlsplit(base).hostname.rstrip('.').lower()
    if host == 'localhost' or host.endswith('.localhost'):
        return ''
    try:
        host_ip = ip_address(host)
    except ValueError:
        pass
    else:
        host_ip = getattr(host_ip, 'ipv4_mapped', None) or host_ip
        if host_ip.is_loopback or host_ip.is_unspecified:
            return ''
    return base + 'image/'


def user_recipients():
    active = {}
    shared_emails = set()
    for user in users.Users().get_users():
        mail = address(user['email'])
        if not mail or not user['user_id'] or not user['is_active'] or user['is_archived']:
            continue
        if mail in active:
            shared_emails.add(mail)
        active[mail] = user
    return {mail: user for mail, user in active.items() if mail not in shared_emails}


def subscriber_for(email):
    db = database.MonitorDatabase()
    row = db.select_single('SELECT * FROM newsletter_recipients WHERE email = ?', [email])
    if not row:
        db.action('INSERT OR IGNORE INTO newsletter_recipients (email, token) VALUES (?, ?)',
                  [email, secrets.token_urlsafe(32)])
        row = db.select_single('SELECT * FROM newsletter_recipients WHERE email = ?', [email])
    return row


def subscriber_from_token(token):
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        return None
    return database.MonitorDatabase().select_single(
        'SELECT r.email, t.token, r.all_disabled FROM newsletter_preference_tokens t '
        'JOIN newsletter_recipients r ON r.email = t.email WHERE t.token = ? AND t.expires_at > ?',
        [token, helpers.timestamp()],
    )


def issue_preference_token(email):
    token = secrets.token_urlsafe(32)
    now = helpers.timestamp()
    db = database.MonitorDatabase()
    with db.transaction():
        db.action('DELETE FROM newsletter_preference_tokens WHERE expires_at <= ?', [now])
        db.action('INSERT INTO newsletter_preference_tokens (token, email, expires_at) VALUES (?, ?, ?)',
                  [token, email, now + _TOKEN_LIFETIME])
    return token


def subscribed(subscriber, newsletter_id):
    row = database.MonitorDatabase().select_single(
        'SELECT COALESCE(p.subscribed, 1 - r.all_disabled) AS subscribed '
        'FROM newsletter_recipients r LEFT JOIN newsletter_preferences p '
        'ON p.email = r.email AND p.newsletter_id = ? WHERE r.email = ?',
        [newsletter_id, subscriber['email']],
    )
    return bool(row and row['subscribed'])


def preference_options(subscriber):
    from plexpy import newsletters

    mail = subscriber['email']
    registered = mail in user_recipients()
    options = []
    for row in newsletters.get_newsletters():
        if not row['active']:
            continue
        config = newsletters.get_newsletter_config(row['id'], load_config_options=False)
        if not config:
            continue
        if config['agent_id'] in newsletters.PERSONAL_AGENT_IDS:
            eligible = registered
        elif config['config']['formatted'] and not config['config']['save_only']:
            eligible = mail in configured_addresses(email_settings(config['email_config']))
        else:
            eligible = False
        if eligible:
            options.append({'id': row['id'], 'name': row['friendly_name'] or row['agent_label'],
                            'subscribed': subscribed(subscriber, row['id'])})
    return options


def save_preferences(subscriber, options, operation, selected):
    db = database.MonitorDatabase()
    email = subscriber['email']
    with db.transaction():
        if operation in ('unsubscribe_all', 'subscribe_all'):
            db.action('UPDATE newsletter_recipients SET all_disabled = ? WHERE email = ?',
                      [int(operation == 'unsubscribe_all'), email])
            db.action('DELETE FROM newsletter_preferences WHERE email = ?', [email])
        else:
            for option in options:
                db.upsert('newsletter_preferences', {'subscribed': int(str(option['id']) in selected)},
                          {'email': email, 'newsletter_id': option['id']})


def preferences_url(subscriber, newsletter_id):
    base = helpers.public_base_url() or helpers.get_plexpy_url().rstrip('/') + '/'
    return base + 'newsletter_preferences?' + urlencode({
        'token': subscriber['token'], 'newsletter_id': newsletter_id,
    })


def send_recipient(settings, subscriber, newsletter_id, subject, html, plaintext, message_id, reply_id=None,
                   test=False):
    if not test and not subscribed(subscriber, newsletter_id):
        return False
    link = dict(subscriber, token=issue_preference_token(subscriber['email']))
    url = preferences_url(link, newsletter_id)
    footer = f'<p style="text-align:center"><a href="{escape(url, quote=True)}">Manage newsletter preferences</a></p>'
    if '</body>' in html:
        html = html.replace('</body>', footer + '</body>', 1)
    else:
        html += footer
    if isinstance(plaintext, str):
        plaintext += '\n\nManage newsletter preferences\n' + url
    config = dict(settings, to=[subscriber['email']], cc=[], bcc=[], html_support=1)
    return notifiers.EMAIL(config).notify(subject=subject, body=html, plaintext=plaintext,
                                         msg_id=message_id, reply_msg_id=reply_id, inline_images=True)


def claim(newsletter_id, email, start, message_id):
    result = database.MonitorDatabase().action(
        'INSERT OR IGNORE INTO newsletter_deliveries (newsletter_id, email, period_start, message_id) '
        'VALUES (?, ?, ?, ?)', [newsletter_id, email, start, message_id])
    return result.rowcount == 1


def finish(newsletter_id, email, start, success, user_id=None, episode_ids=()):
    db = database.MonitorDatabase()
    with db.transaction():
        if success:
            db.action('UPDATE newsletter_deliveries SET success = 1 '
                      'WHERE newsletter_id = ? AND email = ? AND period_start = ?', [newsletter_id, email, start])
            for episode_id in episode_ids:
                db.action('INSERT OR IGNORE INTO newsletter_seen_episodes (user_id, episode_id) VALUES (?, ?)',
                          [user_id, episode_id])
        else:
            db.action('DELETE FROM newsletter_deliveries '
                      'WHERE newsletter_id = ? AND email = ? AND period_start = ? AND success = 0',
                      [newsletter_id, email, start])


def previous_message_id(newsletter_id, email):
    row = database.MonitorDatabase().select_single(
        'SELECT message_id FROM newsletter_deliveries WHERE newsletter_id = ? AND email = ? AND success = 1 '
        'ORDER BY period_start DESC LIMIT 1', [newsletter_id, email])
    return row['message_id'] if row else None
