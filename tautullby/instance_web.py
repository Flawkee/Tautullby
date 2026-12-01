"""Resolve an instance once per HTTP request and enforce its access boundary."""

from urllib.parse import urlsplit

import cherrypy

import tautullby
from tautullby import instances
from tautullby.emby import EmbyClient


AGGREGATE_COMMANDS = frozenset({
    'get_activity', 'get_home_stats', 'get_history', 'get_libraries', 'get_users', 'get_plays_by_genre',
    'get_plays_by_date', 'get_plays_per_month',
})
AGGREGATE_VIEWS = frozenset({
    'home', 'current_activity', 'current_activity_header', 'home_stats', 'recently_added', 'history',
    'get_history', 'libraries', 'get_library_list', 'users', 'get_user_list', 'graphs', 'get_plays_by_genre',
    'settings', 'emby_instances', 'get_emby_instances', 'get_multi_instance_view', 'configUpdate',
    'get_plays_by_date', 'get_plays_per_month',
})
LEGACY_LINKS = frozenset({'newsletter', 'newsletter_preferences', 'newsletter_auth', 'image'})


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
    elif method in AGGREGATE_VIEWS and len(registry.enabled()) > 1:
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


def verified_connection(url, key, web_url='', expected=None, verify=True):
    url, key, web_url = url.strip().rstrip('/'), key.strip(), web_url.strip()
    for address in (url, web_url):
        if not address and address == web_url:
            continue
        parsed = urlsplit(address)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment):
            raise ValueError('Enter an HTTP or HTTPS URL for the Emby server.')
        parsed.port  # Check malformed port numbers before sending credentials.
    if not url or not key:
        raise ValueError('An Emby URL and API key are required.')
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
    parsed = urlsplit(url)
    settings = {'pms_token': key, 'pms_identifier': str(info['Id']), 'pms_url_override': url,
                'pms_url': url, 'pms_ip': parsed.hostname, 'pms_port': parsed.port or (443 if parsed.scheme == 'https' else 80),
                'pms_ssl': int(parsed.scheme == 'https'), 'pms_url_manual': 1,
                'pms_web_url': web_url, 'pms_name': info.get('ServerName') or 'Emby', 'notify_upload_posters': 2,
                'verify_ssl_cert': int(verify)}
    return info, settings
