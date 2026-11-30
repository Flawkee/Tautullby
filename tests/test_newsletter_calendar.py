import json
from datetime import timezone
from pathlib import Path
from queue import Queue
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

import arrow
import pytest
from apscheduler.schedulers.background import BackgroundScheduler

import tautullby
from tautullby import newsletter_delivery as delivery
from tautullby import newsletter_handler as handler
from tautullby import newsletter_reporting as reporting
from tautullby import newsletters, notifiers, webserve
from tautullby.emby_users import emby_user_id


ANCHOR = arrow.get('2026-11-30T10:00:00+02:00')
NATIVE = 'e9874f4d-75bc-4501-b959-1a4ee0d874ac'
VIEWER = emby_user_id(NATIVE)


@pytest.fixture
def setup(app_config, app_db, tmp_path, monkeypatch):
    monkeypatch.setattr(tautullby, 'PROG_DIR', str(Path(__file__).resolve().parents[1]))
    monkeypatch.setattr(tautullby, 'HTTP_ROOT', '/')
    monkeypatch.setattr(tautullby, 'SYS_TIMEZONE', timezone.utc)
    app_config.HTTP_BASE_URL = 'https://reports.example.test'
    app_config.HTTP_HOST = '127.0.0.1'
    app_config.NEWSLETTER_DIR = str(tmp_path)
    app_config.PMS_IDENTIFIER = 'demo-server'
    for user_id, name, email in [(VIEWER, 'Avery', 'avery@example.test'),
                                 (2, 'Private name A', 'two@example.test'),
                                 (3, 'Private name B', 'three@example.test')]:
        app_db.action("INSERT INTO users (user_id, username, email, is_active, shared_libraries) "
                      "VALUES (?, ?, ?, 1, '14')", [user_id, name, email])
    return app_db


def add_play(db, id, user, key, media_type, start, length, paused=0, series=0, completed=100, reference=None):
    db.action("INSERT INTO session_history (id, reference_id, user_id, rating_key, media_type, "
              "started, stopped, paused_counter, grandparent_rating_key, view_offset, section_id) "
              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 14)",
              [id, reference or id, user, key, media_type, start, start + length, paused, series, completed * 1000])
    db.action("INSERT INTO session_history_metadata "
              "(id, title, grandparent_title, duration, rating_key) VALUES (?, ?, ?, 100000, ?)",
              [id, f'Title {key}', f'Series {series}', key])


@pytest.mark.parametrize('frequency,start,end,cron', [
    ('weekly', '2026-11-23', '2026-11-30', '0 9 * * 1'),
    ('monthly', '2026-10-01', '2026-11-01', '0 9 1 * *'),
    ('yearly', '2025-01-01', '2026-01-01', '0 9 1 1 *'),
])
def test_completed_calendar_windows_and_first_day_cron(frequency, start, end, cron):
    config = {'frequency': frequency, 'send_time': '09:00', 'send_timezone': 'Asia/Jerusalem', 'week_start': 0}
    left, right = reporting.calendar_window(config, ANCHOR)
    assert (left.format('YYYY-MM-DD'), right.format('YYYY-MM-DD')) == (start, end)
    assert reporting.calendar_cron(config) == cron


def test_most_watched_and_recap_show_series_episodes_and_time(setup):
    agent = newsletters.MostWatched(as_of=ANCHOR)
    start = agent.start_time + 500
    add_play(setup, 1, VIEWER, 91, 'movie', start, 3600, paused=600)
    add_play(setup, 2, VIEWER, 11, 'episode', start, 1500, series=9)
    add_play(setup, 3, VIEWER, 11, 'episode', start + 3000, 300, series=9, reference=2)
    add_play(setup, 4, 2, 91, 'movie', start, 1800)
    add_play(setup, 5, 3, 12, 'episode', start, 1800, series=9)
    html = agent.generate_newsletter(preview=True)
    assert not agent.template_error
    stats = agent.data['stats']
    assert (stats['movies'], stats['movie_minutes'], stats['series'], stats['episodes'],
            stats['episode_minutes']) == (1, 80, 1, 2, 60)
    assert stats['top_series'][0]['plays'] == 2
    assert stats['top_movies'][0]['viewers'] == 2
    assert html.index('Series watched') < html.index('Episodes watched') < html.index('Episode watch time')
    assert '>1 hour 20 min</td>' in html and '>1 hour</td>' in html

    viewer = delivery.user_recipients()['avery@example.test']
    recap = newsletters.ViewingRecap(as_of=ANCHOR, recipient=viewer)
    recap.source = agent.source
    recap.coverage_start = agent.coverage_start
    recap.client, recap.native_users = None, {}
    html = recap.generate_newsletter(preview=True)
    assert not recap.template_error
    assert recap.data['stats']['movie_minutes'] == 50
    assert recap.data['stats']['episode_minutes'] == 30
    assert recap.data['comparison']['viewers'] == 2
    assert recap.data['comparison']['movie_minutes'] == 15
    assert recap.data['comparison']['series'] == 0.5
    assert 'Popular on the server' in html and 'Active-viewer average' in html
    assert 'Private name A' not in html and 'Private name B' not in html


@pytest.mark.parametrize('kind, content', [
    ('most_watched', 'Most watched movies'),
    ('viewing_recap', 'Hi Avery'),
    ('catch_up', 'New unwatched episode'),
])
def test_calendar_test_and_scheduled_delivery(setup, monkeypatch, kind, content):
    monkeypatch.setattr(arrow, 'utcnow', lambda: ANCHOR.to('UTC'))
    scheduler = BackgroundScheduler(timezone=timezone.utc)
    queue = Queue()
    monkeypatch.setattr(handler, 'NEWSLETTER_SCHED', scheduler)
    monkeypatch.setattr(handler, 'NEWSLETTER_QUEUE', queue)
    newsletter_id = newsletters.add_newsletter_config(newsletters.AGENT_IDS[kind])
    assert newsletters.set_newsletter_config(
        newsletter_id, active='1', newsletter_config_send_timezone='Asia/Jerusalem',
        newsletter_config_test_recipient='avery@example.test',
        newsletter_email_smtp_server='mail.example.test', newsletter_email_to=['avery@example.test'],
    )
    start = int(ANCHOR.shift(days=-3).timestamp())
    add_play(setup, 1, VIEWER, 90, 'movie', start, 1800)
    add_play(setup, 2, VIEWER, 19, 'episode', start, 1800, series=9)

    def emby_response(client, path, **params):
        if path == '/Users':
            return [{'Id': NATIVE}]
        if path == '/Items':
            return {'Items': [{'Id': '20', 'SeriesId': '9', 'SeriesName': 'Bright Harbor',
                               'Name': 'New unwatched episode', 'DateCreated': ANCHOR.shift(days=-2).isoformat()}]}
        assert path == f'/Users/{NATIVE}/Items'
        return {'Items': [{'Id': key, 'UserData': {'Played': False}} for key in params['Ids'].split(',')]}

    monkeypatch.setattr(newsletters.pmsconnect.PmsConnect, '_get', emby_response)
    sent = []

    def notify(emailer, subject, body, **kwargs):
        assert emailer.config['to'] == ['avery@example.test']
        assert not emailer.config['cc'] and not emailer.config['bcc']
        assert content in body
        sent.append(subject)
        return True

    monkeypatch.setattr(delivery.notifiers.EMAIL, 'notify', notify)
    assert handler.notify(newsletter_id=newsletter_id, notify_action='test')
    job = scheduler.get_job(f'newsletter-{newsletter_id}')
    assert job is not None
    run_at = job.trigger.get_next_fire_time(None, ANCHOR.shift(days=-1).datetime)
    assert run_at == ANCHOR.floor('day').shift(hours=9).datetime
    job.func(*job.args)
    assert handler.notify(**queue.get_nowait())
    assert len(sent) == 2


def test_catch_up_uses_emby_watched_status_and_sends_each_episode_once(setup, monkeypatch):
    monkeypatch.setattr(tautullby.CONFIG, 'NEWSLETTER_SELF_HOSTED', True)
    newsletter_id = newsletters.add_newsletter_config(newsletters.AGENT_IDS['catch_up'])
    other_id = newsletters.add_newsletter_config(newsletters.AGENT_IDS['catch_up'])
    add_play(setup, 10, VIEWER, 19, 'episode', 1000, 600, series=9)
    add_play(setup, 11, VIEWER, 22, 'episode', 1000, 600, series=9)
    agent = newsletters.CatchUp(as_of=ANCHOR, newsletter_id=newsletter_id,
                                email_config={'smtp_server': 'mail.example.test'})
    candidates = [
        {'Id': str(key), 'SeriesId': '9', 'SeriesName': 'Bright Harbor', 'SeriesPrimaryImageTag': 'series-tag',
         'Name': f'Episode {key}', 'IndexNumber': key, 'ParentIndexNumber': 2}
        for key in (20, 21, 22)
    ]

    class Client:
        def _get(self, path, **params):
            assert path == f'/Users/{NATIVE}/Items'
            assert params['EnableUserData'] == 'true'
            return {'Items': [{'Id': key, 'UserData': {'Played': key == '21'}}
                              for key in params['Ids'].split(',')]}

    def source():
        agent.client, agent.native_users, agent.source = Client(), {VIEWER: NATIVE}, candidates

    monkeypatch.setattr(agent, 'prepare_source', source)
    sent = []

    def send(emailer, subject, body, **kwargs):
        sent.append((emailer.config['to'], body))
        assert not emailer.config['cc'] and not emailer.config['bcc']
        return True

    monkeypatch.setattr(delivery.notifiers.EMAIL, 'notify', send)
    cfg = newsletters.get_newsletter_config(newsletter_id, load_config_options=False)
    assert handler.send_calendar_newsletter(agent, cfg, 'on_cron')
    assert len(sent) == 1
    assert sent[0][0] == ['avery@example.test']
    assert 'Episode 20' in sent[0][1] and 'Episode 21' not in sent[0][1] and 'Episode 22' not in sent[0][1]
    poster_info = setup.select_single('SELECT img_hash, img, rating_key FROM image_hash_lookup')
    assert poster_info['img'] == '/Items/9/Images/Primary?tag=series-tag'
    assert str(poster_info['rating_key']) == '9'
    assert f'src="https://reports.example.test/image/{poster_info["img_hash"]}"' in sent[0][1]
    assert 'Manage newsletter preferences' in sent[0][1]
    assert not handler.send_calendar_newsletter(agent, cfg, 'on_cron')
    agent.newsletter_id = other_id
    assert not handler.send_calendar_newsletter(
        agent, newsletters.get_newsletter_config(other_id, load_config_options=False), 'on_cron')


def test_preferences_are_scoped_to_address_and_allow_resubscribe(setup, monkeypatch):
    monkeypatch.setattr(handler, 'NEWSLETTER_SCHED', BackgroundScheduler(timezone=timezone.utc))
    first = newsletters.add_newsletter_config(newsletters.AGENT_IDS['most_watched'])
    second = newsletters.add_newsletter_config(newsletters.AGENT_IDS['viewing_recap'])
    setup.action("UPDATE newsletters SET active = 1, email_config = ? WHERE id = ?",
                 [json.dumps({'to': ['outside@example.test'], 'cc': ['OUTSIDE@EXAMPLE.TEST'],
                              'bcc': ['outside@example.test']}), first])
    setup.action('UPDATE newsletters SET active = 1 WHERE id = ?', [second])
    outside = delivery.subscriber_for('outside@example.test')
    viewer = delivery.subscriber_for('avery@example.test')
    outside_token = delivery.issue_preference_token(outside['email'])
    viewer_token = delivery.issue_preference_token(viewer['email'])
    assert delivery.subscriber_from_token(outside_token)['email'] == 'outside@example.test'
    assert {row['id'] for row in delivery.preference_options(outside)} == {first}
    assert {row['id']: row['subscribed'] for row in delivery.preference_options(viewer)} == {first: False, second: True}
    delivery.save_preferences(outside, delivery.preference_options(outside), 'save', {str(second)})
    assert not delivery.subscribed(outside, first)
    assert not delivery.configured_addresses(newsletters.get_newsletter_config(first)['email_config'])
    assert delivery.subscribed(viewer, second)
    assert newsletters.set_newsletter_config(first, newsletter_email_bcc=['outside@example.test'])
    assert delivery.preference_options(outside)[0]['subscribed']
    delivery.save_preferences(viewer, delivery.preference_options(viewer), 'unsubscribe_all', set())
    assert not delivery.subscribed(viewer, second)

    monkeypatch.setattr(webserve, 'get_session_csrf_token', lambda: 'csrf-key')
    monkeypatch.setattr(webserve, 'serve_template', lambda **kwargs: kwargs)
    monkeypatch.setattr(webserve.cherrypy.request, 'method', 'GET')
    route = webserve.WebInterface()
    assert not any(row['subscribed'] for row in route.newsletter_preferences(
        token=viewer_token, operation='subscribe_all')['options'])
    monkeypatch.setattr(webserve.cherrypy.request, 'method', 'POST')
    with pytest.raises(webserve.cherrypy.HTTPError) as error:
        route.newsletter_preferences(token=viewer_token, operation='subscribe_all')
    assert error.value.code == 403
    for subscribed in (True, False, True):
        monkeypatch.setattr(webserve.cherrypy.request, 'method', 'POST')
        with pytest.raises(webserve.cherrypy.HTTPRedirect) as redirect:
            route.newsletter_preferences(token=viewer_token, newsletter_id=second,
                                         operation='save', selected=str(second) if subscribed else None,
                                         csrf_token='csrf-key')
        assert redirect.value.status == 303
        url = urlsplit(redirect.value.urls[0])
        assert url.path == '/newsletter_preferences'
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        assert query == {'token': viewer_token, 'newsletter_id': str(second), 'saved': '1'}
        monkeypatch.setattr(webserve.cherrypy.request, 'method', 'GET')
        result = route.newsletter_preferences(**query)
        assert result['saved'] and next(row for row in result['options'] if row['id'] == second)['subscribed'] is subscribed


def test_signup_and_admin_concurrent_edit_do_not_restore_an_opted_out_recipient(setup, monkeypatch):
    monkeypatch.setattr(handler, 'NEWSLETTER_SCHED', BackgroundScheduler(timezone=timezone.utc))
    first, second = [newsletters.add_newsletter_config(newsletters.AGENT_IDS['most_watched']) for _ in range(2)]
    existing = 'reader@example.test'
    assert newsletters.set_newsletter_config(first, active='1', newsletter_email_to=[existing])
    assert newsletters.set_newsletter_config(second, active='1')
    subscriber = delivery.subscriber_for(existing)
    delivery.save_preferences(subscriber, delivery.preference_options(subscriber), 'save', {str(second)})
    assert delivery.configured_addresses(newsletters.get_newsletter_config(second)['email_config']) == [existing]

    extra = 'extra@example.test'
    assert newsletters.set_newsletter_config(
        first, newsletter_edit_recipients='1', newsletter_email_to=[existing, extra],
        newsletter_recipient_baseline=json.dumps({'to': [existing], 'cc': [], 'bcc': []}),
    )
    assert delivery.configured_addresses(newsletters.get_newsletter_config(first)['email_config']) == [extra]


def test_newsletter_unsubscribe_keeps_the_shared_email_notifier_intact(setup, monkeypatch):
    monkeypatch.setattr(handler, 'NEWSLETTER_SCHED', BackgroundScheduler(timezone=timezone.utc))
    email = 'reader@example.test'
    notifier_id = notifiers.add_notifier_config(notifiers.AGENT_IDS['email'])
    setup.action('UPDATE notifiers SET notifier_config = ? WHERE id = ?',
                 [json.dumps({'to': [email], 'smtp_server': 'mail.example.test'}), notifier_id])
    first, second = [newsletters.add_newsletter_config(newsletters.AGENT_IDS['recently_added']) for _ in range(2)]
    for newsletter_id in (first, second):
        assert newsletters.set_newsletter_config(newsletter_id, active='1', newsletter_email_notifier_id=notifier_id)

    subscriber = delivery.subscriber_for(email)
    delivery.save_preferences(subscriber, delivery.preference_options(subscriber), 'save', {str(second)})
    first_email = newsletters.get_newsletter_config(first)['email_config']
    assert first_email['recipients_configured'] == 1 and not first_email['to']
    first_settings = delivery.email_settings(first_email)
    assert first_settings['smtp_server'] == 'mail.example.test'
    assert not delivery.configured_addresses(first_settings)
    assert delivery.configured_addresses(delivery.email_settings(newsletters.get_newsletter_config(second)['email_config'])) == [email]


def test_each_emailed_preference_link_is_valid_for_30_days(setup, monkeypatch):
    day = 24 * 60 * 60
    now = int(ANCHOR.timestamp())
    monkeypatch.setattr(delivery.helpers, 'timestamp', lambda: now)
    subscriber = delivery.subscriber_for('avery@example.test')
    tokens = []

    def send(emailer, subject, body, **kwargs):
        tokens.append(re.search(r'token=([A-Za-z0-9_-]{43})', body)[1])
        return True

    monkeypatch.setattr(delivery.notifiers.EMAIL, 'notify', send)
    assert delivery.send_recipient({}, subscriber, 1, 'Report', '<body></body>', '', '<one>', test=True)
    now += 5 * day
    assert delivery.send_recipient({}, subscriber, 1, 'Report', '<body></body>', '', '<two>', test=True)
    first, second = tokens
    assert first != second

    now += 25 * day - 1
    assert delivery.subscriber_from_token(first)['email'] == subscriber['email']
    assert delivery.subscriber_from_token(second)['email'] == subscriber['email']
    now += 1
    assert not delivery.subscriber_from_token(first)
    assert delivery.subscriber_from_token(second)['email'] == subscriber['email']
    now += 5 * day
    assert not delivery.subscriber_from_token(second)


def test_existing_preference_links_get_one_grace_period(monkeypatch):
    now = int(ANCHOR.timestamp())
    monkeypatch.setattr(delivery.helpers, 'timestamp', lambda: now)
    token = 'A' * 43
    with sqlite3.connect(':memory:') as connection:
        cursor = connection.cursor()
        cursor.execute('CREATE TABLE newsletter_recipients (email TEXT PRIMARY KEY, token TEXT UNIQUE, all_disabled INTEGER)')
        cursor.execute('INSERT INTO newsletter_recipients VALUES (?, ?, 1)', ['avery@example.test', token])
        delivery.create_tables(cursor)
        expires = now + 30 * 24 * 60 * 60
        assert cursor.execute('SELECT token, expires_at FROM newsletter_preference_tokens').fetchall() == [(token, expires)]
        now = expires
        delivery.create_tables(cursor)
        assert cursor.execute('SELECT expires_at FROM newsletter_preference_tokens').fetchall() == [(expires,)]
        assert cursor.execute('SELECT all_disabled FROM newsletter_recipients').fetchone() == (1,)


def test_failed_delivery_can_retry_and_successful_period_is_claimed_once(setup):
    assert delivery.claim(42, 'viewer@example.test', 100, '<first>')
    assert not delivery.claim(42, 'viewer@example.test', 100, '<duplicate>')
    delivery.finish(42, 'viewer@example.test', 100, False)
    assert delivery.claim(42, 'viewer@example.test', 100, '<retry>')
    delivery.finish(42, 'viewer@example.test', 100, True)
    assert not delivery.claim(42, 'viewer@example.test', 100, '<duplicate>')
    assert delivery.previous_message_id(42, 'viewer@example.test') == '<retry>'
