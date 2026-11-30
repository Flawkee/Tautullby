from contextlib import closing
import json
import sqlite3

from tautullby import database, migration
from tautullby.config import Config


def test_database_upgrade_copies_committed_wal_and_translates_notifications(tmp_path):
    old = tmp_path / migration.OLD_DATABASES[0]
    target = tmp_path / database.FILENAME
    with closing(sqlite3.connect(old)) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            CREATE TABLE session_history (id INTEGER PRIMARY KEY, started INTEGER);
            CREATE TABLE notifiers (id INTEGER, agent_id INTEGER, notifier_config TEXT,
                                   on_plexpyupdate INTEGER, on_plexpyupdate_subject TEXT, custom_conditions TEXT);
            CREATE TABLE notify_log (notify_action TEXT);
            CREATE TABLE newsletters (subject TEXT, message TEXT);
            INSERT INTO session_history VALUES (1, 42);
            INSERT INTO notifiers VALUES (1, 15, '{"script":"notify.sh"}', 1, '{tautulli_update_version}',
                                         '[{"parameter":"plex_url"}]');
            INSERT INTO notify_log VALUES ('on_plexpyupdate');
            INSERT INTO newsletters VALUES ('{tautulli_version}', 'Media added');
        """)
        assert old.with_name(old.name + '-wal').exists()
        # First exercise the snapshot while the committed data is still in the WAL.
        migration.copy_database(old, target)
    migration.migrate_database(tmp_path, database.FILENAME)
    migration.migrate_database(tmp_path, database.FILENAME)
    assert not old.exists()
    recovery = tmp_path / migration.RECOVERY_DIR / 'previous-database.db'
    assert recovery.is_file()
    with closing(sqlite3.connect(target)) as db:
        assert db.execute('SELECT started FROM session_history').fetchall() == [(42,)]
        enabled, subject, conditions, config = db.execute(
            'SELECT on_tautullbyupdate, on_tautullbyupdate_subject, custom_conditions, notifier_config FROM notifiers'
        ).fetchone()
        assert (enabled, subject) == (1, '{tautullby_update_version}')
        assert json.loads(conditions) == [{'parameter': 'emby_url'}]
        assert json.loads(config) == {'script': 'notify.sh', 'legacy_environment': True}
        assert db.execute('SELECT notify_action FROM notify_log').fetchone() == ('on_tautullbyupdate',)
        assert db.execute('SELECT subject, message FROM newsletters').fetchone() == ('{tautullby_version}', 'Media added')


def test_fresh_database_name_is_used_when_migrating_closed_database(tmp_path):
    old = tmp_path / migration.OLD_DATABASES[0]
    with closing(sqlite3.connect(old)) as db:
        db.executescript('CREATE TABLE sample (title); INSERT INTO sample VALUES ("Existing title");')
    migration.migrate_database(tmp_path, database.FILENAME)
    with closing(sqlite3.connect(tmp_path / database.FILENAME)) as db:
        assert db.execute('SELECT title FROM sample').fetchall() == [('Existing title',)]


def test_config_migration_preserves_custom_settings_and_applies_new_environment_precedence(tmp_path, monkeypatch):
    config_file = tmp_path / 'config.ini'
    original = ('[General]\nallow_tautulli_login = 0\nhttp_plex_admin = 0\nplexpy_auto_update = 1\n'
                '[Advanced]\nconfig_version = 22\nunrelated = keep\n[PMS]\npms_plexpass = 1\n'
                '[Monitoring]\nnotify_plexpy_update_repeat = 1\n')
    config_file.write_text(original, encoding='utf-8')
    config = Config(str(config_file), migration_dir=tmp_path)
    assert config.ALLOW_TAUTULLBY_LOGIN == 0
    assert config.HTTP_EMBY_ADMIN == 0
    assert config.TAUTULLBY_AUTO_UPDATE == 1
    assert config.NOTIFY_TAUTULLBY_UPDATE_REPEAT == 1
    assert config.PMS_EMBY_PREMIERE == 1
    saved = config_file.read_text(encoding='utf-8')
    assert 'allow_tautullby_login = 0' in saved and 'unrelated = keep' in saved
    assert all(old not in saved for old in migration.CONFIG_KEYS)
    assert (tmp_path / migration.RECOVERY_DIR / 'previous-config.ini').read_text(encoding='utf-8') == original

    monkeypatch.setenv('TAUTULLI_HTTP_PLEX_ADMIN', '1')
    assert Config(str(config_file)).HTTP_EMBY_ADMIN == 1
    monkeypatch.setenv('TAUTULLBY_HTTP_EMBY_ADMIN', '0')
    assert Config(str(config_file)).HTTP_EMBY_ADMIN == 0


def test_default_directory_moves_and_rebases_managed_paths(tmp_path):
    old = tmp_path / migration.OLD_APP_NAME
    old.mkdir()
    (old / 'branding-logo.png').write_bytes(b'existing logo')
    new = tmp_path / 'Tautullby'
    migration.relocate_directory(new, (old,))
    migration.relocate_directory(new, (old,))
    external = tmp_path / 'custom' / 'backups'
    config = {'General': {'log_dir': str(old / 'logs'), 'backup_dir': str(external)}}
    assert migration.config_names(config, (old,), new)
    assert config['General'] == {'log_dir': str(new / 'logs'), 'backup_dir': str(external)}
    assert not old.exists() and (new / 'branding-logo.png').read_bytes() == b'existing logo'


def test_logs_and_backups_keep_history_under_current_names(tmp_path):
    (tmp_path / 'tautulli.log.1').write_text('previous log', encoding='utf-8')
    (tmp_path / 'tautulli.backup-2026.db.zip').write_bytes(b'backup archive')
    migration.rename_files(tmp_path, 'logs')
    migration.rename_files(tmp_path, 'backups')
    assert (tmp_path / 'tautullby.log.1').read_text(encoding='utf-8') == 'previous log'
    assert (tmp_path / 'tautullby.backup-2026.db.zip').read_bytes() == b'backup archive'


def test_api_aliases_translate_only_compatibility_requests():
    request = {'cmd': 'get_tautulli_info'}
    assert migration.api_request(request)
    assert request == {'cmd': 'get_tautullby_info'}
    assert migration.api_response({'tautullby_version': 'test'}) == {'tautulli_version': 'test'}
    assert not migration.api_request({'cmd': 'get_tautullby_info'})
