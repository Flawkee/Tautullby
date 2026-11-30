from pathlib import Path

from hashing_passwords import check_hash

from tautullby import factory_reset
from tautullby.config import Config


def test_factory_reset_requires_matching_session_and_recreates_setup(tmp_path, app_config):
    app_config.FIRST_RUN_COMPLETE = 1
    app_config.HTTP_ROOT = '/tautullby/'
    app_config.HTTP_PASSWORD = 'previous-password'
    app_config.PMS_TOKEN = 'previous-emby-key'
    app_config.write()
    database = tmp_path / 'tautullby.db'
    database.touch()
    journal = tmp_path / 'tautullby.db-wal'
    journal.touch()
    (tmp_path / 'newsletters').mkdir()
    (tmp_path / 'newsletters' / 'report.html').touch()
    unrelated = tmp_path / 'keep.txt'
    unrelated.touch()

    plan = factory_reset.prepare('admin-session')
    token = plan['token']
    assert not factory_reset.queue(tmp_path, app_config, 'another-session', token)
    assert not factory_reset.queue(tmp_path, app_config, 'admin-session', 'wrong-token')
    assert factory_reset.apply_pending(tmp_path, app_config._config_file) is None
    assert database.exists()
    assert factory_reset.queue(tmp_path, app_config, 'admin-session', token)
    assert not factory_reset.queue(tmp_path, app_config, 'admin-session', token)
    assert database.exists()
    assert factory_reset.apply_pending(tmp_path, app_config._config_file) == plan['password']

    fresh = Config(app_config._config_file)
    assert not fresh.FIRST_RUN_COMPLETE
    assert not fresh.PMS_TOKEN
    assert fresh.HTTP_ROOT == '/tautullby/'
    assert fresh.HTTP_USERNAME == 'tautullby'
    assert fresh.HTTP_PASSWORD == fresh.HTTP_GENERATED_PASSWORD
    assert check_hash(plan['password'], fresh.HTTP_PASSWORD)
    assert not database.exists() and not journal.exists()
    assert not (tmp_path / 'newsletters').exists()
    assert unrelated.exists()
    assert not list(tmp_path.glob('.factory-reset-*'))


def test_factory_reset_restores_files_if_replacing_config_fails(tmp_path, app_config, monkeypatch):
    app_config.FIRST_RUN_COMPLETE = 1
    app_config.write()
    config_path = Path(app_config._config_file)
    old_config = config_path.read_bytes()
    original = tmp_path / 'tautullby.db'
    original.write_bytes(b'old database')
    token = factory_reset.prepare('owner')['token']
    assert factory_reset.queue(tmp_path, app_config, 'owner', token)

    def unavailable(*args):
        raise PermissionError('Config cannot be replaced')

    monkeypatch.setattr(factory_reset, '_atomic_write', unavailable)
    assert factory_reset.apply_pending(tmp_path, config_path) is None
    assert config_path.read_bytes() == old_config
    assert original.read_bytes() == b'old database'
    assert not list(tmp_path.glob('.factory-reset-*'))
