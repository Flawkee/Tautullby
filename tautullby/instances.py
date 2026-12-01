"""Registry and execution scope for independently monitored Emby servers."""

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
from types import ModuleType
from uuid import uuid4


_current = ContextVar('emby_instance', default=None)
registry = None
_REMOVED_STATES = ('deleting', 'removed')

# Settings owned by an Emby connection. App settings are read from the app's
# config even when a request or background task is running on another server.
_SETTINGS = frozenset('''
    HTTP_EMBY_ADMIN ALLOW_GUEST_ACCESS VERIFY_SSL_CERT
    AUTO_UNARCHIVE_USERS BUFFER_THRESHOLD BUFFER_WAIT FREEZE_DB GET_FILE_SIZES GET_FILE_SIZES_HOLD
    HOME_LIBRARY_CARDS LOGGING_IGNORE_INTERVAL METADATA_CACHE_SECONDS MONITOR_PMS_UPDATES MONITORING_INTERVAL
    MOVIE_WATCHED_PERCENT TV_WATCHED_PERCENT MUSIC_WATCHED_PERCENT
    WATCHED_MARKER WATCHED_MARKER_MODE GROUP_HISTORY_TABLES HISTORY_TABLE_ACTIVITY
    NOTIFY_CONSECUTIVE NOTIFY_CONTINUED_SESSION_THRESHOLD NOTIFY_GROUP_RECENTLY_ADDED_GRANDPARENT
    NOTIFY_GROUP_RECENTLY_ADDED_PARENT NOTIFY_UPLOAD_POSTERS NOTIFY_RECENTLY_ADDED_DELAY
    NOTIFY_RECENTLY_ADDED_GRANDPARENT NOTIFY_RECENTLY_ADDED_UPGRADE NOTIFY_REMOTE_ACCESS_THRESHOLD
    NOTIFY_CONCURRENT_BY_IP NOTIFY_CONCURRENT_IPV6_CIDR NOTIFY_CONCURRENT_THRESHOLD
    NOTIFY_NEW_DEVICE_INITIAL_ONLY NOTIFY_SERVER_CONNECTION_THRESHOLD NOTIFY_SERVER_UPDATE_REPEAT
    REFRESH_LIBRARIES_INTERVAL REFRESH_LIBRARIES_ON_STARTUP REFRESH_USERS_INTERVAL REFRESH_USERS_ON_STARTUP
    CACHE_IMAGES CACHE_DIR EXPORT_DIR LOG_DIR NEWSLETTER_DIR NEWSLETTER_AUTH NEWSLETTER_PASSWORD CLEANUP_FILES
    NEWSLETTER_CUSTOM_DIR NEWSLETTER_INLINE_STYLES NEWSLETTER_TEMPLATES NEWSLETTER_SELF_HOSTED
'''.split())


def owns_setting(key):
    return key.startswith(('PMS_', 'WEBSOCKET_', 'PAUSED_')) or key in _SETTINGS


class InstanceConfig:
    def __init__(self, app, settings):
        object.__setattr__(self, 'app', app)
        object.__setattr__(self, 'settings', settings)

    def __getattr__(self, name):
        return getattr(self.settings if owns_setting(name) else self.app, name)

    def __setattr__(self, name, value):
        setattr(self.settings if owns_setting(name) else self.app, name, value)

    @property
    def _config(self):
        result = deepcopy(self.app._config)
        for section, values in self.settings._config.items():
            if isinstance(values, dict):
                result.setdefault(section, {}).update({key: value for key, value in values.items()
                                                       if owns_setting(key.upper())})
        return result

    def get_setting(self, name):
        return getattr(self, name.upper())

    def set_setting(self, name, value):
        return (self.settings if owns_setting(name.upper()) else self.app).set_setting(name, value)

    def process_kwargs(self, options):
        for name, value in options.items():
            self.set_setting(name, value)

    def write(self):
        self.app.write()
        return self.settings.write()


_GLOBALS = {
    'SCHED': lambda: None, 'SCHED_LOCK': threading.Lock, 'NOTIFY_QUEUE': queue.Queue,
    'EMBY_ACCOUNTS_BAD_TOKEN': lambda: None, 'WEBSOCKET': lambda: None,
    'WS_CONNECTED': lambda: False, 'EMBY_SERVER_UP': lambda: None,
    'EMBY_REMOTE_ACCESS_UP': lambda: None,
}


class Instance:
    def __init__(self, record, root, app, primary=False):
        self.record = record
        self.id = record['id']
        self.primary = primary
        self.root = Path(root) if primary else Path(root) / 'instances' / self.id
        self.db = str(self.root / 'tautullby.db')
        self.config_file = str(self.root / 'config.ini')
        self.lock = threading.RLock()
        self.runtime = {}
        self.started = False
        if primary:
            self.config = app
        elif record['state'] == 'deleting':
            self.config = None
        else:
            from tautullby.config import Config

            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            settings = Config(self.config_file, is_import=True, use_environment=False)
            settings._blacklist()
            if not settings.PMS_CLIENT_ID:
                settings.PMS_CLIENT_ID = uuid4().hex
            for key, directory in (('CACHE_DIR', 'cache'), ('EXPORT_DIR', 'exports'),
                                   ('NEWSLETTER_DIR', 'newsletters'), ('LOG_DIR', 'logs')):
                location = self.root / directory
                location.mkdir(exist_ok=True)
                setattr(settings, key, str(location))
            self.config = InstanceConfig(app, settings)

    @property
    def name(self):
        if self.config is None:
            return self.record['name'] or 'Emby'
        return self.record['name'] or self.config.PMS_NAME_OVERRIDE or self.config.PMS_NAME or 'Emby'

    @property
    def enabled(self):
        return self.record['state'] == 'enabled'

    def public_info(self):
        with scope(self):
            import tautullby
            up = tautullby.EMBY_SERVER_UP
        return {'id': self.id, 'name': self.name, 'state': self.record['state'], 'online': up}


class ScopeAwareModule(ModuleType):
    def __getattribute__(self, name):
        item = _current.get()
        if item is not None and not item.primary:
            if name == 'CONFIG':
                return item.config
            if name == 'DB_FILE':
                return item.db
            if name == 'CONFIG_FILE':
                return item.config_file
            if name in _GLOBALS:
                return state(name, _GLOBALS[name])
        return super().__getattribute__(name)

    def __setattr__(self, name, value):
        item = _current.get()
        if item is not None and not item.primary and name in _GLOBALS:
            item.runtime[name] = value
        else:
            super().__setattr__(name, value)


def state(name, factory):
    item = _current.get()
    with item.lock:
        if name not in item.runtime:
            item.runtime[name] = factory()
        return item.runtime[name]


def current():
    return _current.get()


def secondary():
    item = current()
    return item is not None and not item.primary


def set_scope(item):
    return _current.set(item)


def reset_scope(token):
    _current.reset(token)


@contextmanager
def scope(item):
    token = set_scope(item)
    try:
        yield item
    finally:
        reset_scope(token)


def bind(func):
    item = current()
    if func is None or item is None:
        return func

    @wraps(func)
    def run(*args, **kwargs):
        with scope(item):
            return func(*args, **kwargs)

    return run


def scoped_value(name, default, factory):
    return state(name, factory) if secondary() else default


def scoped_url(url):
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    item = current()
    if item is None:
        return url
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != 'instance_id']
    query.append(('instance_id', item.id))
    return urlunsplit(parts._replace(query=urlencode(query)))


class Registry:
    def __init__(self, root, app):
        self.root = Path(root)
        self.path = self.root / 'emby-instances.json'
        self.app = app
        self.lock = threading.RLock()
        if self.path.is_file():
            self.data = json.loads(self.path.read_text(encoding='utf-8'))
            if 'grants' in self.data:
                del self.data['grants']
                self.save()
        else:
            primary = str(uuid4())
            self.data = {'primary': primary, 'default': primary, 'instances': [
                {'id': primary, 'emby_id': app.PMS_IDENTIFIER or '', 'name': '', 'state': 'enabled'},
            ]}
            self.save()
        self.instances = {record['id']: Instance(record, root, app, record['id'] == self.data['primary'])
                          for record in self.data['instances']}

    @property
    def primary(self):
        return self.instances[self.data['primary']]

    @property
    def default(self):
        with self.lock:
            return self.instances[self.data['default']]

    def get(self, identifier):
        with self.lock:
            item = self.instances.get(identifier)
            return item if item and item.record['state'] not in _REMOVED_STATES else None

    def registered(self):
        with self.lock:
            return tuple(item for item in self.instances.values() if item.record['state'] not in _REMOVED_STATES)

    def runtime_members(self):
        return (self.primary, *(item for item in self.registered() if not item.primary))

    def pending_deletions(self):
        with self.lock:
            return tuple(item for item in self.instances.values() if item.record['state'] == 'deleting')

    def enabled(self):
        with self.lock:
            return tuple(item for item in self.instances.values() if item.enabled)

    def save(self):
        with tempfile.NamedTemporaryFile(dir=self.root, mode='w', encoding='utf-8', delete=False) as tmp:
            path = Path(tmp.name)
            try:
                json.dump(self.data, tmp, ensure_ascii=False, indent=2)
                tmp.flush()
                os.fsync(tmp.fileno())
                tmp.close()
                os.replace(path, self.path)
            finally:
                path.unlink(missing_ok=True)

    def identify_primary(self, emby_id):
        with self.lock:
            if self.primary.enabled and not self.primary.record['emby_id']:
                self.primary.record['emby_id'] = str(emby_id)
                self.save()

    def add(self, emby_id, display_name, settings, make_default=False):
        with self.lock:
            if any(str(item.record['emby_id']).casefold() == str(emby_id).casefold()
                   for item in self.instances.values()):
                raise ValueError('This Emby server is already registered.')
            record = {'id': str(uuid4()), 'emby_id': str(emby_id), 'name': display_name, 'state': 'enabled'}
            item = Instance(record, self.root, self.app)
            item.config.settings.process_kwargs(settings)
            item.config.settings.write()
            self.data['instances'].append(record)
            previous_default = self.data['default']
            if make_default:
                self.data['default'] = item.id
            try:
                self.save()
            except OSError:
                self.data['instances'].pop()
                self.data['default'] = previous_default
                raise
            self.instances[item.id] = item
            return item

    def change_state(self, item, status):
        if status not in ('enabled', 'disabled', 'archived'):
            raise ValueError('Unknown instance status.')
        with self.lock:
            if item is self.default and status != 'enabled':
                raise ValueError('Select a different default instance first.')
            if item.record['state'] in _REMOVED_STATES:
                raise ValueError('This Emby instance is being deleted.')
            if status == 'archived' and item.enabled:
                raise ValueError('Disable this Emby instance before archiving it.')
            previous = item.record['state']
            item.record['state'] = status
            try:
                self.save()
            except OSError:
                item.record['state'] = previous
                raise

    def set_default(self, item):
        with self.lock:
            if not item.enabled:
                raise ValueError('The default Emby instance must be enabled.')
            previous = self.data['default']
            self.data['default'] = item.id
            try:
                self.save()
            except OSError:
                self.data['default'] = previous
                raise

    def queue_deletion(self, item):
        with self.lock:
            if item is self.default or item.record['state'] not in ('disabled', 'archived'):
                raise ValueError('Disable this Emby instance before deleting it.')
            previous = item.record['state']
            previous_name = item.record['name']
            item.record['name'] = item.name
            item.record['state'] = 'deleting'
            try:
                self.save()
            except OSError:
                item.record['state'] = previous
                item.record['name'] = previous_name
                raise


def initialize(root, config):
    global registry
    registry = Registry(root, config)
    sys.modules['tautullby'].__class__ = ScopeAwareModule
    return registry
