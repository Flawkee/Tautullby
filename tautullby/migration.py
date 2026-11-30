"""Read the names used by older installations at the upgrade boundary."""

from contextlib import closing
from functools import wraps
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile


OLD_APP_NAME = 'Tautulli'
OLD_DATABASES = ('tautulli.db', 'plexpy.db')
OLD_COOKIE_PREFIX = 'tautulli_token_'
RECOVERY_DIR = '.upgrade-backup'
CONFIG_KEYS = {
    'allow_tautulli_login': 'allow_tautullby_login',
    'http_plex_admin': 'http_emby_admin',
    'notify_plexpy_update_repeat': 'notify_tautullby_update_repeat',
    'plexpy_auto_update': 'tautullby_auto_update',
    'pms_plexpass': 'pms_emby_premiere',
}
_PREVIOUS_LOGS = {
    'tautulli.log': 'tautullby.log',
    'tautulli_api.log': 'tautullby_api.log',
    'plex_websocket.log': 'emby_websocket.log',
    'plexapi.log': 'media_objects.log',
    'plexapi_script.log': 'script.log',
}
_PATH_SETTINGS = ('https_cert', 'https_cert_chain', 'https_key', 'log_dir',
                  'backup_dir', 'cache_dir', 'export_dir', 'newsletter_dir')
_ACTIONS = {'on_plexpyupdate': 'on_tautullbyupdate', 'on_plexpydbcorrupt': 'on_tautullbydbcorrupt'}
_PARAMETERS = {
    'plex_id': 'emby_id', 'plex_slug': 'emby_slug', 'plex_url': 'emby_url',
    'plex_watch_url': 'emby_watch_url', 'plex_guid': 'emby_guid',
    'pre_tautulli': 'pre_tautullby',
    'plexpy_update_commit': 'tautullby_update_commit', 'plexpy_update_behind': 'tautullby_update_behind',
    **{'tautulli_' + name: 'tautullby_' + name for name in (
        'branch', 'commit', 'remote', 'version', 'install_type', 'platform', 'platform_release',
        'platform_version', 'platform_linux_distro', 'platform_device_name', 'python_version', 'public_url',
        'update_behind', 'update_changelog', 'update_commit', 'update_exe', 'update_pkg',
        'update_release_url', 'update_tar', 'update_version', 'update_zip',
    )},
}
_API_COMMANDS = {
    'get_tautulli_info': 'get_tautullby_info', 'get_plexpy_url': 'get_tautullby_url',
    'get_plex_log': 'get_emby_log', 'download_plex_log': 'download_emby_log',
    'open_plex_xml': 'open_emby_xml',
}
_API_LOGS = {'tautulli': 'tautullby', 'tautulli_api': 'tautullby_api', 'plex_websocket': 'emby_websocket'}
_PREFERENCES = {'PublishServerOnPlexOnlineKey': 'PublishServerOnEmbyOnlineKey'}
_RETIRED_FILES = (
    'PlexPy.py', 'Tautulli.py', 'website/docs/images/pip_install_plexapi.png',
    'data/interfaces/default/css/tautulli-dataTables.css', 'data/interfaces/default/css/tautulli.css',
    'data/interfaces/default/js/ace/theme-tautulli.js', 'data/interfaces/default/js/tables/plex_logs.js',
    *('data/interfaces/default/images/' + name for name in (
        'logo-tautulli-100.png', 'logo-tautulli-45.png', 'logo-tautulli-newsletter.png',
        'logo-tautulli.png', 'logo-tautulli.svg', 'tautulli.png', 'tautulli.svg',
    )),
)


def env(key, default=None):
    current = 'TAUTULLBY_' + key
    if current in os.environ:
        return os.environ[current]
    previous = next((old.upper() for old, new in CONFIG_KEYS.items() if new.upper() == key), key)
    for prefix in ('TAUTULLI_', 'TAUTULLBY_'):
        if prefix + previous in os.environ:
            return os.environ[prefix + previous]
    return default


def config_names(sections, relocated=(), data_dir=None):
    changed = False
    for section in sections.values():
        if not isinstance(section, dict):
            continue
        for key in list(section):
            old = key.lower()
            if old in CONFIG_KEYS:
                section.setdefault(CONFIG_KEYS[old], section[key])
                del section[key]
                changed = True
            elif old in _PATH_SETTINGS and data_dir and section[key] and isinstance(section[key], str):
                path = rebase_path(Path(section[key]), relocated, data_dir)
                if path != Path(section[key]):
                    section[key] = str(path)
                    changed = True
    general = sections.get('General', {})
    if all(str(general.get(key, '')).casefold() == OLD_APP_NAME.casefold() for key in ('git_user', 'git_repo')):
        general.update(git_user='Flawkee', git_repo='Tautullby')
        changed = True
    pms = sections.get('PMS', {})
    if str(pms.get('pms_web_url', '')).rstrip('/') == 'https://app.plex.tv/desktop':
        pms['pms_web_url'] = ''
        changed = True
    if pms.get('pms_update_channel') in ('plex', 'plexpass'):
        pms['pms_update_channel'] = 'beta' if pms['pms_update_channel'] == 'plexpass' else 'emby'
        changed = True
    return changed


def rebase_path(path, candidates, data_dir):
    if path.is_absolute():
        for old in candidates:
            if path.is_relative_to(old):
                return data_dir / path.relative_to(old)
    return path


def relocate_directory(data_dir, candidates):
    """Move a managed default directory as a unit before opening any files."""
    if data_dir.exists():
        return
    for old in candidates:
        if old.is_dir():
            data_dir.parent.mkdir(parents=True, exist_ok=True)
            old.rename(data_dir)
            return


def _archive(path, data_dir, name=None):
    recovery = data_dir / RECOVERY_DIR
    recovery.mkdir(mode=0o700, exist_ok=True)
    target = recovery / (name or path.name)
    number = 0
    while os.path.lexists(target):
        number += 1
        target = recovery / f'{name or path.name}.{number}'
    os.replace(path, target)


def migrate_database(data_dir, filename):
    """Use SQLite's backup API so committed WAL contents travel with the database."""
    target = data_dir / filename
    previous = [data_dir / name for name in OLD_DATABASES if (data_dir / name).is_file()]
    if not previous:
        return
    if not target.exists():
        descriptor, temporary = tempfile.mkstemp(prefix='.database-upgrade-', dir=data_dir)
        os.close(descriptor)
        try:
            copy_database(previous[0], temporary)
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)
    for old in previous:
        # Keep the previous database and any journals together for manual recovery.
        recovery_name = 'previous-database.db' if old.name == OLD_DATABASES[0] else 'earlier-database.db'
        for suffix in ('-wal', '-shm', '-journal'):
            sidecar = old.with_name(old.name + suffix)
            if sidecar.is_file():
                _archive(sidecar, data_dir, recovery_name + suffix)
        _archive(old, data_dir, recovery_name)


def copy_database(previous, target):
    with closing(sqlite3.connect(Path(previous).resolve().as_uri() + '?mode=ro', uri=True)) as source:
        with closing(sqlite3.connect(target)) as destination:
            source.backup(destination)
            with destination:
                destination.execute('BEGIN')
                normalize_database(destination)


def rename_files(directory, kind):
    directory = Path(directory)
    if not directory.is_dir():
        return
    for entry in directory.iterdir():
        if not entry.is_file():
            continue
        new = None
        if kind == 'logs':
            for old, filename in _PREVIOUS_LOGS.items():
                if entry.name == old or re.fullmatch(re.escape(old) + r'\.\d+', entry.name):
                    new = filename + entry.name[len(old):]
                    break
        elif entry.name.startswith('tautulli.backup-') and entry.name.endswith('.db.zip'):
            new = 'tautullby' + entry.name[len('tautulli'):]
        if new:
            target = directory / new
            if not target.exists():
                entry.rename(target)
            else:
                _archive(entry, directory, new)


def retire_parser_settings(data_dir):
    old = data_dir / 'plexapi.config.ini'
    if old.is_file():
        _archive(old, data_dir, 'media-parser.ini')


def save_previous_config(config, data_dir):
    recovery = data_dir / RECOVERY_DIR
    recovery.mkdir(mode=0o700, exist_ok=True)
    target = recovery / 'previous-config.ini'
    if not target.exists():
        shutil.copy2(config, target)


def retire_replaced_source(program_dir):
    """A source-archive update overlays files. Remove only known superseded paths."""
    if not (program_dir / 'tautullby' / 'migration.py').is_file():
        return
    is_checkout = (program_dir / '.git').exists()
    for relative in ('plexpy', 'lib/plexapi'):
        path = program_dir / relative
        if not path.is_dir() or path.is_symlink() or not path.resolve().is_relative_to(program_dir):
            continue
        if not is_checkout and (path / '__init__.py').is_file():
            shutil.rmtree(path)
        elif all((entry.is_dir() or entry.suffix == '.pyc') and not entry.is_symlink()
                 for entry in path.rglob('*')):
            shutil.rmtree(path)
    if is_checkout:
        return
    for relative in _RETIRED_FILES:
        path = program_dir / relative
        if path.parent.resolve().is_relative_to(program_dir) and (path.is_file() or path.is_symlink()):
            path.unlink()


def notification_names(value):
    """Translate only known notification fields, leaving ordinary prose alone."""
    if not isinstance(value, str):
        return value
    for old, new in _PARAMETERS.items():
        value = re.sub(r'(?<=\{)' + re.escape(old) + r'(?=[!}:])', new, value)
        value = re.sub(r'("parameter"\s*:\s*")' + re.escape(old) + r'(?=")',
                       lambda match: match[1] + new, value)
    return value


def previous_database(db):
    columns = {row[1] for row in db.execute('PRAGMA table_info(notifiers)')}
    return any(action in columns for action in _ACTIONS)


def normalize_database(db):
    """Normalize schemas before table upgrades and before reading imported rows."""
    columns = {row[1] for row in db.execute('PRAGMA table_info(notifiers)')}
    scripts_need_compatibility = any(action in columns for action in _ACTIONS)
    for old, new in _ACTIONS.items():
        for suffix in ('', '_subject', '_body'):
            before, after = old + suffix, new + suffix
            if before not in columns:
                continue
            if after in columns:
                missing = f'{after} IS NULL' if suffix else f'COALESCE({after}, 0) = 0'
                db.execute(f'UPDATE notifiers SET {after} = {before} WHERE {missing}')
                db.execute(f'ALTER TABLE notifiers DROP COLUMN {before}')
            else:
                db.execute(f'ALTER TABLE notifiers RENAME COLUMN {before} TO {after}')
            columns.discard(before)
            columns.add(after)
    if any(row[1] == 'notify_action' for row in db.execute('PRAGMA table_info(notify_log)')):
        db.executemany('UPDATE notify_log SET notify_action = ? WHERE notify_action = ?',
                       ((new, old) for old, new in _ACTIONS.items()))
    if scripts_need_compatibility and {'id', 'agent_id', 'notifier_config'} <= columns:
        for row_id, settings in db.execute('SELECT id, notifier_config FROM notifiers WHERE agent_id = 15'):
            try:
                config = json.loads(settings) if settings else {}
            except (TypeError, ValueError):
                continue
            if isinstance(config, dict):
                config.setdefault('legacy_environment', True)
                db.execute('UPDATE notifiers SET notifier_config = ? WHERE id = ?',
                           (json.dumps(config), row_id))
    db.create_function('upgrade_notification_names', 1, notification_names)
    for table in ('notifiers', 'newsletters'):
        for _, field, *_ in db.execute(f'PRAGMA table_info({table})'):
            if not re.fullmatch(r'[a-z_]+', field):
                continue
            if field.endswith(('_subject', '_body')) or field in ('custom_conditions', 'subject', 'body', 'message'):
                db.execute(f'UPDATE {table} SET {field} = upgrade_notification_names({field}) '
                           f'WHERE instr({field}, ?) > 0 OR instr({field}, ?) > 0', ('plex', 'tautulli'))


def api_request(kwargs):
    command = kwargs.get('cmd')
    if not isinstance(command, str):
        return False
    kwargs['cmd'] = _API_COMMANDS.get(command, command)
    for name, aliases in (('logfile', _API_LOGS), ('notify_action', _ACTIONS), ('pref', _PREFERENCES)):
        if isinstance(kwargs.get(name), str) and kwargs[name] in aliases:
            kwargs[name] = aliases[kwargs[name]]
    return command in _API_COMMANDS


def api_response(value):
    previous = {new: old for old, new in _PARAMETERS.items()}
    if isinstance(value, dict):
        return {previous.get(key, key): api_response(item) for key, item in value.items()}
    if isinstance(value, list):
        return [api_response(item) for item in value]
    return value


def preserve_api_fields(command, data):
    if not isinstance(data, dict):
        return
    if command == 'get_settings':
        for field, alias in CONFIG_KEYS.items():
            for section in (data, *data.values()):
                if isinstance(section, dict) and alias in section:
                    section[field] = section[alias]
    elif command == 'get_server_info' and 'pms_emby_premiere' in data:
        data['pms_plexpass'] = data['pms_emby_premiere']
    elif command == 'get_stream_data' and 'pre_tautullby' in data:
        data['pre_tautulli'] = data['pre_tautullby']


def install_web_aliases(interface):
    def legacy_route(name, method):
        @wraps(method)
        def route(self, *args, **kwargs):
            if 'plextv' in kwargs and name == 'open_plex_xml':
                kwargs.setdefault('emby_accounts', kwargs.pop('plextv'))
            result = method(self, *args, **kwargs)
            return api_response(result) if name == 'get_tautulli_info' else result
        return route

    for name, target in _API_COMMANDS.items():
        method = getattr(interface, target)
        if getattr(method, 'exposed', False):
            setattr(interface, name, legacy_route(name, method))


def script_env(current):
    """Keep the original inputs available to user-managed notification scripts."""
    return {
        'PLEX_URL': current['EMBY_URL'], 'PLEX_TOKEN': current['EMBY_TOKEN'],
        'PLEX_USER_TOKEN': current['EMBY_USER_TOKEN'], 'PLEXAPI_LOG_PATH': current['TAUTULLBY_SCRIPT_LOG_PATH'],
        **{'TAUTULLI_' + name: current['TAUTULLBY_' + name] for name in (
            'URL', 'PUBLIC_URL', 'APIKEY', 'ENCODING', 'PYTHON_VERSION',
        )},
    }
