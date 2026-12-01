"""Resolve an instance once per HTTP request and enforce its access boundary."""

from urllib.parse import urlsplit

import cherrypy

import tautullby
from tautullby import config, helpers, instances
from tautullby.emby import EmbyClient, server_url


AGGREGATE_COMMANDS = frozenset({
    'get_activity', 'get_home_stats', 'get_history', 'get_libraries', 'get_users', 'get_plays_by_genre',
    'get_plays_by_date', 'get_plays_per_month',
})
AGGREGATE_VIEWS = frozenset({
    'home', 'get_activity', 'home_stats', 'library_stats', 'get_recently_added', 'history',
    'get_history', 'libraries', 'get_library_list', 'users', 'get_user_list', 'graphs', 'get_plays_by_genre',
    'get_user_names', 'history_table_modal', 'refresh_users_list', 'refresh_libraries_list',
    'get_plays_by_dayofweek', 'get_plays_by_hourofday', 'get_plays_by_top_10_platforms', 'get_plays_by_top_10_users',
    'get_plays_by_stream_type', 'get_concurrent_streams_by_stream_type', 'get_plays_by_source_resolution',
    'get_plays_by_stream_resolution', 'get_stream_type_by_top_10_platforms', 'get_stream_type_by_top_10_users',
    'settings', 'emby_instances', 'get_emby_instances', 'get_multi_instance_view', 'configUpdate',
    'get_plays_by_date', 'get_plays_per_month',
})
LEGACY_LINKS = frozenset({'newsletter', 'newsletter_preferences', 'newsletter_auth', 'image'})

INSTANCE_FORM_SWITCHES = (
    'pms_url_manual', 'cache_images', 'monitor_pms_updates', 'notify_server_update_repeat',
    'refresh_users_on_startup', 'auto_unarchive_users', 'refresh_libraries_on_startup',
)
INSTANCE_FORM_INTERVALS = {
    'pms_update_check_interval': ('Emby update check interval', None),
    'refresh_users_interval': ('Users refresh interval', 24),
    'refresh_libraries_interval': ('Libraries refresh interval', 24),
}


def instance_form_settings(settings=None):
    keys = (*INSTANCE_FORM_SWITCHES, *INSTANCE_FORM_INTERVALS, 'pms_logs_folder')
    return {key: getattr(settings, key.upper()) if settings else config._CONFIG_DEFINITIONS[key.upper()][-1]
            for key in keys}


def submitted_instance_settings(fields):
    settings = {key: int(helpers.bool_true(fields[key])) for key in INSTANCE_FORM_SWITCHES if key in fields}
    if 'pms_logs_folder' in fields:
        settings['pms_logs_folder'] = str(fields['pms_logs_folder']).strip()
    for key, (label, limit) in INSTANCE_FORM_INTERVALS.items():
        if key in fields:
            value = helpers.cast_to_int(fields[key])
            if value < 1 or (limit is not None and value > limit):
                bounds = f'between 1 and {limit}' if limit else 'at least 1'
                raise ValueError(f'{label} must be {bounds} hours.')
            settings[key] = value
    if settings.get('pms_logs_folder', '').startswith(('~', '%')):
        raise ValueError('Enter the full path to the Emby logs folder.')
    return settings


def instance_connection_url(host, port, secure, prefix):
    base = server_url(host, port, helpers.bool_true(secure))
    prefix = str(prefix).strip()
    if not base:
        raise ValueError('Enter an Emby host and a port between 1 and 65535.')
    if prefix and (not prefix.startswith('/') or prefix.startswith('//') or any(c in prefix for c in '?#\\')):
        raise ValueError('The URL path must begin with a single slash.')
    return base + prefix


def endpoint():
    return cherrypy.request.path_info.strip('/').split('/', 1)[0]


def selected():
    return getattr(cherrypy.request, 'emby_selection', None)


def combined():
    return bool(instances.registry and selected() == 'all' and len(instances.registry.enabled()) > 1)


def browser_scope():
    if not instances.registry:
        return ''
    if len(instances.registry.enabled()) == 1 and not getattr(cherrypy.request, 'emby_explicit', False):
        return ''
    return selected() or ''


def global_admin():
    login = cherrypy.request.login
    return not tautullby.AUTH_ENABLED or (isinstance(login, dict) and login.get('user_group') == 'admin')


def settings_mode():
    registry = instances.registry
    if registry:
        if selected() == 'all':
            return 'app'
        if browser_scope() and len(registry.registered()) > 1:
            return 'instance'
    return 'legacy'


def start_request():
    from tautullby import webauth

    registry = instances.registry
    if registry is None:
        return
    request = cherrypy.request
    method = endpoint()
    explicit = request.params.pop('instance_id', None)
    if explicit is not None and not isinstance(explicit, str):
        raise cherrypy.HTTPError(400, 'Select one Emby instance.')
    payload = webauth.decode_jwt_token()
    origin = registry.get(payload.get('instance_id')) if payload else None
    if payload and origin is None and payload.get('instance_id') in (None, ''):
        origin = registry.primary
    if method in LEGACY_LINKS:
        implicit = registry.primary.id
    elif method == 'api' or request.path_info in ('/auth/login', '/auth/signin', '/auth/logout'):
        implicit = registry.default.id
    elif payload and payload.get('user_group') != 'admin' and payload.get('user_id'):
        implicit = origin.id if origin else registry.default.id
    elif method in ('home', 'libraries', 'users', 'history', 'graphs', 'settings', 'emby_instances') and len(registry.enabled()) > 1:
        implicit = 'all'
    else:
        implicit = registry.default.id
    selection = explicit or implicit
    if selection == 'all':
        if method == 'api':
            if request.params.get('cmd') not in AGGREGATE_COMMANDS:
                raise cherrypy.HTTPError(400, 'This API command requires one Emby instance.')
        elif method not in AGGREGATE_VIEWS:
            raise cherrypy.HTTPError(400, 'This operation requires one Emby instance.')
        item = registry.default
    else:
        item = registry.get(selection)
        if item is None:
            raise cherrypy.HTTPError(404, 'Emby instance not found.')
    request.emby_selection = selection
    request.emby_explicit = explicit is not None
    request.emby_scope_token = instances.set_scope(item)
    request.hooks.attach('on_end_request', end_request, priority=95, failsafe=True)


def end_request():
    token = getattr(cherrypy.request, 'emby_scope_token', None)
    if token is not None:
        instances.reset_scope(token)


def authorize_session(payload):
    if instances.registry is None:
        return
    if payload.get('user_group') == 'admin':
        return
    current = instances.current()
    if selected() == 'all' or current is None or payload.get('instance_id') != current.id or not current.enabled:
        raise cherrypy.HTTPError(403, 'Sign in to this Emby instance to continue.')


def display_instances(login):
    registry = instances.registry
    if not registry:
        return []
    if login.get('user_group') == 'admin':
        records = registry.enabled()
    else:
        item = registry.get(login.get('instance_id'))
        records = [item] if item and item.enabled else []
    return [item.public_info() for item in records]


def checked_emby_url(address):
    parsed = urlsplit(address)
    if (any(char.isspace() for char in address) or parsed.scheme not in ('http', 'https')
            or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError('Enter an HTTP or HTTPS URL for the Emby server.')
    parsed.port
    return parsed


def same_emby_address(first, second):
    def parts(address):
        url = checked_emby_url(address)
        return url.scheme, url.hostname, url.port or (443 if url.scheme == 'https' else 80), url.path.rstrip('/')

    try:
        return bool(first and second and parts(first) == parts(second))
    except ValueError:
        return False


def verified_connection(url, key, web_url='', expected=None, verify=True):
    url, key, web_url = url.strip().rstrip('/'), key.strip(), web_url.strip()
    if not url or not key:
        raise ValueError('An Emby URL and API key are required.')
    parsed = checked_emby_url(url)
    if web_url:
        checked_emby_url(web_url)
    client = EmbyClient(url=url, token=key, verify=verify)
    if expected is not None:
        public = client._json(client.request('/System/Info/Public', token=''))
        if not public or str(public.get('Id')).casefold() != str(expected).casefold():
            raise ValueError('The URL must identify the registered Emby server.')
    info = client._get('/System/Info')
    if not isinstance(info, dict) or not info.get('Id'):
        raise ValueError('Emby rejected the API key or could not be reached.')
    if expected is not None and str(info['Id']).casefold() != str(expected).casefold():
        raise ValueError('The URL identifies a different Emby server. Add a new instance instead.')
    settings = {'pms_token': key, 'pms_identifier': str(info['Id']), 'pms_url_override': url,
                'pms_url': url, 'pms_ip': parsed.hostname, 'pms_port': parsed.port or (443 if parsed.scheme == 'https' else 80),
                'pms_ssl': int(parsed.scheme == 'https'), 'pms_url_manual': 1,
                'pms_web_url': web_url, 'pms_name': info.get('ServerName') or 'Emby', 'notify_upload_posters': 2,
                'pms_version': info.get('Version', ''),
                'verify_ssl_cert': int(verify)}
    return info, settings
