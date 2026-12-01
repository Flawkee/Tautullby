from contextlib import closing
from datetime import timezone
from html import unescape
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

import arrow
import cherrypy
import pytest
from apscheduler.schedulers.background import BackgroundScheduler

import tautullby
from tautullby import database, emby_analytics, helpers, instance_backup, instance_removal, instance_web, instances, multi_views, newsletter_delivery, newsletter_handler, newsletters, webauth
from tautullby.emby import EmbyClient
from tests.test_newsletter_calendar import ANCHOR, NATIVE, VIEWER, add_play


@pytest.fixture
def catalog(app_db, tmp_path, app_config, monkeypatch):
    app_config.PMS_IDENTIFIER = 'alpha'
    app_config.PMS_TOKEN = 'alpha-token'
    app_config.BACKUP_DIR = str(tmp_path / 'backups')
    app_config.HTTP_BASE_URL = 'https://reports.example.test'
    app_config.NEWSLETTER_DIR = str(tmp_path)
    app_config.NEWSLETTER_SELF_HOSTED = True
    app_config.write()
    monkeypatch.setattr(tautullby, 'CONFIG_FILE', str(tmp_path / 'config.ini'))
    registry = instances.Registry(tmp_path, app_config)
    monkeypatch.setattr(instances, 'registry', registry)
    monkeypatch.setattr(tautullby, '__class__', instances.ScopeAwareModule)
    secondary = registry.add('beta', 'Beta', {
        'pms_identifier': 'beta', 'pms_token': 'beta-token', 'newsletter_self_hosted': 1})
    with instances.scope(secondary):
        tautullby.dbcheck()
    return registry, secondary


def test_context_uses_independent_configuration_and_database(catalog):
    registry, other = catalog
    with instances.scope(registry.primary):
        database.MonitorDatabase().insert('users', {'user_id': 9, 'username': 'Alpha viewer'})
    with instances.scope(other):
        assert tautullby.CONFIG.PMS_TOKEN == 'beta-token'
        assert tautullby.CONFIG.HTTP_BASE_URL == 'https://reports.example.test'
        assert not database.MonitorDatabase().select_single('SELECT * FROM users WHERE user_id = 9')
        database.MonitorDatabase().insert('users', {'user_id': 9, 'username': 'Beta viewer'})
        callback = instances.bind(lambda: database.MonitorDatabase().filename)
    assert callback() == other.db
    with instances.scope(registry.primary):
        assert database.MonitorDatabase().select_single('SELECT username FROM users WHERE user_id = 9') == {
            'username': 'Alpha viewer'}
    with pytest.raises(ValueError, match='already registered'):
        registry.add('BETA', 'Duplicate', {})


def test_rendered_image_urls_use_the_owner_instance(catalog):
    registry, other = catalog
    with instances.scope(other):
        image = helpers.page('pms_image_proxy', '/Items/42/Images/Primary?tag=art', 42)
        combined_image = helpers.page('pms_image_proxy', rating_key=42, instance_id=registry.primary.id)
    assert parse_qs(urlsplit(image).query) == {
        'img': ['/Items/42/Images/Primary?tag=art'], 'rating_key': ['42'], 'instance_id': [other.id]}
    assert parse_qs(urlsplit(combined_image).query)['instance_id'] == [registry.primary.id]


def test_combined_search_groups_verified_copies_and_keeps_local_id_collisions(catalog):
    registry, other = catalog
    results = multi_views.combine_search_results([
        (registry.primary, {'movie': [
            {'rating_key': '42', 'title': 'Shared movie', 'guids': ['imdb://tt100']},
            {'rating_key': '9', 'title': 'Same name', 'guids': ['imdb://tt101', 'tmdb://5']},
            {'rating_key': '10', 'title': 'Unmatched', 'guids': []},
        ]}),
        (other, {'movie': [
            {'rating_key': '99', 'title': 'Shared movie', 'guids': ['IMDB://tt100'], 'thumb': '/Items/99/Images/Primary'},
            {'rating_key': '9', 'title': 'Same name', 'guids': ['imdb://tt102', 'tmdb://5']},
            {'rating_key': '10', 'title': 'Unmatched', 'guids': []},
        ]}),
    ])['movie']
    assert len(results) == 5
    assert results[0]['instance_id'] == other.id
    assert [(row['instance_id'], row['rating_key']) for row in results[0]['sources']] == [
        (registry.primary.id, '42'), (other.id, '99')]
    assert all(len(row['sources']) == 1 for row in results[1:])


def test_emby_admin_access_uses_the_authenticated_role_from_the_sign_in_instance(catalog, monkeypatch):
    registry, other = catalog
    other.config.HTTP_EMBY_ADMIN = 1
    other.config.ALLOW_GUEST_ACCESS = 1
    payload = {'instance_id': other.id, 'user_id': VIEWER, 'user_group': 'admin'}
    monkeypatch.setattr(webauth, 'decode_jwt_token', lambda: payload.copy())
    monkeypatch.setattr(webauth, 'get_jwt_token', lambda: 'sign-in-token')
    monkeypatch.setattr(instance_web, 'selected', lambda: registry.primary.id)
    with instances.scope(other):
        db = database.MonitorDatabase()
        db.insert('users', {'user_id': VIEWER, 'username': 'Viewer', 'is_admin': 1, 'is_active': 1, 'allow_guest': 1})
        db.insert('user_login', {'user_id': VIEWER, 'jwt_token': 'sign-in-token'})
    with instances.scope(registry.primary):
        instance_web.authorize_session(webauth.check_jwt_token())
        payload['user_group'] = 'guest'
        with pytest.raises(cherrypy.HTTPError, match='Sign in to this Emby instance'):
            instance_web.authorize_session(webauth.check_jwt_token())
        payload['user_group'] = 'admin'
        other.config.HTTP_EMBY_ADMIN = 0
        assert webauth.check_jwt_token() is None


def test_local_login_can_be_disabled_with_emby_admin_enabled_on_another_instance(catalog):
    registry, other = catalog
    registry.app.FIRST_RUN_COMPLETE = 1
    registry.app.ALLOW_TAUTULLBY_LOGIN = 0
    registry.app.HTTP_EMBY_ADMIN = 0
    other.config.HTTP_EMBY_ADMIN = 1
    assert webauth.tautullby_login_disabled()
    registry.change_state(other, 'disabled')
    assert not webauth.tautullby_login_disabled()


def test_new_instance_can_be_saved_as_the_only_default(catalog):
    registry, _ = catalog
    settings = instance_web.submitted_instance_settings({
        'cache_images': '0', 'refresh_users_interval': '8', 'notify_server_update_repeat': '1',
        'pms_update_channel': 'beta', 'pms_update_distro': 'linux', 'pms_update_distro_build': 'test',
    })
    assert set(settings) == {'cache_images', 'refresh_users_interval', 'notify_server_update_repeat'}
    new = registry.add('gamma', 'Gamma', settings, make_default=True)
    assert registry.default is new
    assert instances.Registry(registry.root, registry.app).default.id == new.id
    assert new.config.REFRESH_USERS_INTERVAL == 8
    assert new.config.NOTIFY_SERVER_UPDATE_REPEAT
    assert not new.config.CACHE_IMAGES
    assert instance_web.instance_connection_url('::1', '8920', '1', '/media') == 'https://[::1]:8920/media'
    with pytest.raises(ValueError, match='between 1 and 24'):
        instance_web.submitted_instance_settings({'refresh_libraries_interval': '25'})


def test_instance_registry_and_database_restore(catalog, tmp_path):
    registry, other = catalog
    registry.set_default(other)
    for item in (registry.primary, other):
        with instances.scope(item):
            database.MonitorDatabase().insert('users', {'user_id': 11, 'username': item.id})
    archived = instance_backup.create()
    target = tmp_path / 'restored'
    instance_backup.restore(archived, target)
    saved = json.loads((target / 'emby-instances.json').read_text(encoding='utf-8'))
    assert saved['primary'] == registry.primary.id
    assert saved['default'] == other.id
    for item, filename in ((registry.primary, target / 'tautullby.db'),
                           (other, target / 'instances' / other.id / 'tautullby.db')):
        with closing(sqlite3.connect(filename)) as db:
            assert db.execute('SELECT username FROM users WHERE user_id = 11').fetchone() == (item.id,)
    with pytest.raises(ValueError, match='empty data directory'):
        instance_backup.restore(archived, target)


def test_secondary_removal_requires_disabling_and_erases_the_directory_on_startup(catalog):
    registry, _ = catalog
    other = registry.add('gamma', 'Gamma', {})
    Path(other.db).touch()
    with pytest.raises(ValueError, match='Disable'):
        registry.change_state(other, 'archived')
    with pytest.raises(ValueError, match='Disable'):
        registry.queue_deletion(other)
    registry.change_state(other, 'disabled')
    registry.change_state(other, 'archived')
    assert other.root.is_dir()
    registry.queue_deletion(other)
    reloaded = instances.Registry(registry.root, registry.app)
    assert reloaded.get(other.id) is None
    instance_removal.apply_pending(reloaded)
    assert not reloaded.pending_deletions()
    assert not other.root.exists()
    assert Path(registry.primary.db).exists()
    assert reloaded.add('gamma', 'Re-added', {}).id != other.id


def test_primary_removal_preserves_local_login_and_other_instances(catalog):
    registry, other = catalog
    first = registry.primary
    with closing(sqlite3.connect(first.db)) as db, db:
        db.execute("INSERT INTO user_login (user_group, jwt_token) VALUES ('admin', 'local-cookie')")
        db.execute("INSERT INTO user_login (user_id, user_group, jwt_token) VALUES (8, 'admin', 'emby-cookie')")
        db.execute('INSERT INTO session_history (id, rating_key) VALUES (23, 5)')
    registry.app.PMS_UUID = 'local-install'
    registry.set_default(other)
    registry.change_state(first, 'disabled')
    registry.queue_deletion(first)
    instance_removal.apply_pending(registry)
    assert registry.registered() == (other,)
    assert registry.runtime_members() == (first, other)
    assert webauth.login_instance(registry, {'instance_id': first.id, 'user_id': None}) is first
    assert webauth.login_instance(registry, {'instance_id': first.id, 'user_id': 8}) is None
    assert registry.app.PMS_UUID == 'local-install'
    assert registry.app.PMS_TOKEN == ''
    assert other.config.PMS_TOKEN == 'beta-token'
    with closing(sqlite3.connect(first.db)) as db:
        assert db.execute('SELECT jwt_token FROM user_login').fetchall() == [('local-cookie',)]
        assert db.execute('SELECT COUNT(*) FROM session_history').fetchone() == (0,)


def test_dashboard_cards_combine_movies_and_keep_instance_sources(catalog, monkeypatch):
    registry, other = catalog
    registry.app.HOME_STATS_CARDS = ['top_movies', 'most_concurrent']
    monkeypatch.setattr('tautullby.helpers.timestamp', lambda: 1000)
    for item in (registry.primary, other):
        with instances.scope(item):
            db = database.MonitorDatabase()
            add_play(db, 1, VIEWER, 90, 'movie', 500, 300)
            db.insert('emby_item_identity', {'item_id': '90', 'provider_ids': '[["imdb", "tt123"]]', 'genres': 'Drama'})
    cards = multi_views.dashboard_stats(30, 'plays', 10)
    movie, = cards[0]['rows']
    assert movie['total_plays'] == 2
    assert {source['instance_id'] for source in movie['sources']} == {registry.primary.id, other.id}
    assert cards[1]['rows'][0]['count'] == 2


def test_preference_tokens_and_recipients_stay_with_the_sending_instance(catalog):
    registry, other = catalog
    address = 'shared@example.test'
    tokens = {}
    for item in (registry.primary, other):
        with instances.scope(item):
            db = database.MonitorDatabase()
            agent = newsletters.add_newsletter_config(newsletters.AGENT_IDS['most_watched'])
            assert agent == 1
            db.action('UPDATE newsletters SET active = 1, email_config = ? WHERE id = ?', [
                json.dumps({'to': [address], 'cc': [address], 'bcc': [address]}), agent])
            subscriber = newsletter_delivery.subscriber_for(address)
            token = newsletter_delivery.issue_preference_token(address)
            tokens[item.id] = token
            url = newsletter_delivery.preferences_url(dict(subscriber, token=token), agent)
            assert parse_qs(urlsplit(url).query)['instance_id'] == [item.id]
            assert newsletter_delivery.claim(agent, address, 100, 'delivery')
            assert not newsletter_delivery.claim(agent, address, 100, 'retry')

    with instances.scope(registry.primary):
        assert not newsletter_delivery.subscriber_from_token(tokens[other.id])
        subscriber = newsletter_delivery.subscriber_from_token(tokens[registry.primary.id])
        newsletter_delivery.save_preferences(subscriber, newsletter_delivery.preference_options(subscriber),
                                             'unsubscribe_all', set())
        assert not newsletter_delivery.subscribed(subscriber, 1)
        assert not newsletter_delivery.configured_addresses(newsletters.get_newsletter_config(1)['email_config'])
    with instances.scope(other):
        assert not newsletter_delivery.subscriber_from_token(tokens[registry.primary.id])
        subscriber = newsletter_delivery.subscriber_from_token(tokens[other.id])
        assert newsletter_delivery.subscribed(subscriber, 1)
        assert newsletter_delivery.configured_addresses(newsletters.get_newsletter_config(1)['email_config']) == [address]


def play(instance_id, provider_ids, **kwargs):
    row = {'instance_id': instance_id, 'instance_name': instance_id, 'id': 1, 'reference_id': 1,
           'media_type': 'movie', 'rating_key': 50, 'user_id': 10, 'title': 'Film',
           'genres': 'Action;Drama', 'provider_ids': json.dumps(provider_ids),
           'started': 50, 'stopped': 150, 'paused_counter': 20}
    return dict(row, **kwargs)


def test_matching_titles_preserve_distinct_play_ids_and_verified_viewers():
    first = play('a', [['imdb', 'tt10'], ['tmdb', '1']], connect_account_id='verified')
    second = play('b', [['tmdb', '1']], connect_account_id='verified')
    result, = emby_analytics.rankings([first, second], 0, 200)['movie']
    assert (result['plays'], result['seconds'], result['viewers']) == (2, 160, 1)
    assert [row['instance_id'] for row in result['copies']] == ['a', 'b']
    second['connect_account_id'] = None
    assert emby_analytics.rankings([first, second], 0, 200)['movie'][0]['viewers'] == 2
    conflicting = play('c', [['tmdb', '1'], ['imdb', 'tt20']])
    assert len(emby_analytics.rankings([first, second, conflicting], 0, 200)['movie']) == 3


def test_genres_overlap_and_grouped_play_is_counted_per_instance():
    first = play('a', [], genres='Action;action;Drama')
    second = play('a', [], id=2, started=152, stopped=172, paused_counter=0)
    other = play('b', [], genres='', media_type='episode', series_genres='Action')
    result = {row['label']: (row['seconds'], row['plays'])
              for row in emby_analytics.genres([first, second, other], 100, 200)}
    assert result == {'Action': (100, 2), 'Drama': (60, 1)}

    card = emby_analytics.genre_card([first, second, other], 100, 200, 10, combined=True)
    assert card['stat_type'] == 'total_plays'
    assert [(row['title'], row['total_plays'], [source['instance_id'] for source in row['sources']])
            for row in card['rows']] == [('Action', 2, ['a', 'b']), ('Drama', 1, ['a'])]


def test_registered_instance_refuses_a_different_server(catalog, monkeypatch):
    registry, _ = catalog
    contacted = []

    def request(method, url, headers, **kwargs):
        contacted.append((url, headers.get('X-Emby-Token')))
        return object()

    monkeypatch.setattr('tautullby.emby._session.request', request)
    monkeypatch.setattr(EmbyClient, '_json', lambda self, response: {'Id': 'wrong-server'})
    registry.app.PMS_URL_OVERRIDE = 'https://the-emby-host.example.test'
    with instances.scope(registry.primary):
        assert EmbyClient().request('/Sessions') is None
        assert EmbyClient().request('/Users') is None
    assert contacted == [('https://the-emby-host.example.test/emby/System/Info/Public', None)]
    assert registry.app.PMS_IDENTIFIER == 'alpha'


@pytest.mark.parametrize('kind', ['viewing_recap', 'catch_up'])
def test_personal_delivery_for_same_address_is_independent(catalog, monkeypatch, kind):
    registry, other = catalog
    address = 'avery@example.test'
    monkeypatch.setattr(arrow, 'utcnow', lambda: ANCHOR.to('UTC'))
    monkeypatch.setattr(tautullby, 'SYS_TIMEZONE', timezone.utc)
    monkeypatch.setattr(tautullby, 'PROG_DIR', str(Path(__file__).resolve().parents[1]))
    monkeypatch.setattr(newsletter_handler, 'NEWSLETTER_SCHED', BackgroundScheduler(timezone=timezone.utc))
    sent = []

    def emby_response(client, path, **params):
        if path == '/Users':
            return [{'Id': NATIVE}]
        if path == '/Items':
            return {'Items': [
                {'Id': key, 'SeriesId': '9', 'SeriesName': 'Bright Harbor', 'Name': label,
                 'DateCreated': ANCHOR.shift(days=-2).isoformat()}
                for key, label in (('20', 'Latest episode'), ('21', 'Already played on Emby'))]}
        assert path == f'/Users/{NATIVE}/Items'
        return {'Items': [{'Id': key, 'UserData': {'Played': key == '21'}} for key in params['Ids'].split(',')]}

    def notify(emailer, subject, body, **kwargs):
        assert emailer.config['to'] == [address]
        assert not emailer.config['cc'] and not emailer.config['bcc']
        if kind == 'catch_up':
            assert 'Latest episode' in body and 'Already played on Emby' not in body
        else:
            assert 'Hi ' + instances.current().name in body
        match = re.search(r'href="([^"]*/newsletter_preferences[^"]*)"', body)
        assert match
        query = parse_qs(urlsplit(unescape(match[1])).query)
        assert query['instance_id'] == [instances.current().id]
        sent.append((instances.current().id, query['token'][0]))
        return True

    monkeypatch.setattr(newsletters.pmsconnect.PmsConnect, '_get', emby_response)
    monkeypatch.setattr(newsletter_delivery.notifiers.EMAIL, 'notify', notify)
    for item in (registry.primary, other):
        with instances.scope(item):
            newsletter_handler.reset_scheduler(BackgroundScheduler(timezone=timezone.utc))
            db = database.MonitorDatabase()
            db.action('INSERT INTO users (user_id, username, email, is_active, shared_libraries) VALUES (?, ?, ?, 1, ?)',
                      [VIEWER, item.name, address, '14'])
            start = int(ANCHOR.shift(days=-3).timestamp())
            add_play(db, 1, VIEWER, 90, 'movie', start, 1800)
            add_play(db, 2, VIEWER, 19, 'episode', start, 1800, series=9)
            agent = newsletters.add_newsletter_config(newsletters.AGENT_IDS[kind])
            assert newsletters.set_newsletter_config(
                agent, active='1', newsletter_config_send_timezone='Asia/Jerusalem',
                newsletter_email_smtp_server='mail.example.test', newsletter_email_to=[address],
                newsletter_email_cc=['copy@example.test'], newsletter_email_bcc=['hidden@example.test'])
            assert newsletter_handler.notify(newsletter_id=agent, notify_action='on_cron')
            assert not newsletter_handler.notify(newsletter_id=agent, notify_action='on_cron')
    assert [identity for identity, _ in sent] == [registry.primary.id, other.id]
    assert sent[0][1] != sent[1][1]
    for index, item in enumerate((registry.primary, other)):
        with instances.scope(item):
            assert newsletter_delivery.subscriber_from_token(sent[index][1])['email'] == address
            assert not newsletter_delivery.subscriber_from_token(sent[1 - index][1])
