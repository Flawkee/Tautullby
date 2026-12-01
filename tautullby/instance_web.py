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
INSTANCE_ADMIN_ROUTES = frozenset('''
    home_stats get_home_stats get_activity get_history get_library_list get_user_list get_all_users
    get_library_media_info get_libraries get_users get_user_ips get_user_logins get_library_stats
    get_library_settings get_user_details get_user_table get_users_table get_libraries_table
    refresh_users_list refresh_libraries_list get_library_cards get_media_info get_artist_albums
    get_notifiers_table get_notifier_config get_notifier_config_modal get_notifier_parameters
    add_notifier_config delete_notifier send_notification send_manual_on_created
    set_notifier_config update_notifier_config test_notifier get_notification_log delete_notification_log
    get_notify_text_preview zapier_test_hook
    get_newsletters_table get_newsletter_config get_newsletter_config_modal add_newsletter_config delete_newsletter set_newsletter_config
    update_newsletter_config newsletter_preview real_newsletter send_newsletter test_newsletter get_newsletter_log
    delete_newsletter_log get_newsletters get_notifiers newsletter_config notifier_config
    logs get_log get_emby_log get_emby_logs download_emby_log get_notification_log
    settings configUpdate verify_emby_server check_pms_token get_server_resources get_server_id
    get_pms_update get_server_info get_server_update_params get_server_list get_emby_instances
    emby_instances update_emby_instance edit_user edit_user_dialog edit_library edit_library_dialog
    delete_user delete_library delete_history terminate_session check_new_newsletter_agents
    get_stream_data get_stream_details get_export_fields export_metadata get_export_list export_metadata_modal
    download_export get_export delete_export exporter_docs get_sync get_sync_list delete_sync
    get_plays_by_genre get_full_users_list get_full_libraries_list get_user get_library get_user_names
    get_library_sections get_user_recently_watched get_synced_items get_sync_lists delete_sync_rows
    get_sync_transcode_queue
'''.split())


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
    return not tautullby.AUTH_ENABLED or bool(isinstance(login, dict) and login.get('global_admin'))


def settings_mode():
    registry = instances.registry
    if registry:
        if selected() == 'all':
            return 'app'
        if not global_admin() or (browser_scope() and len(registry.registered()) > 1):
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
    elif payload and payload.get('user_id') and not registry.is_promoted(origin, payload.get('emby_user_id')):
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
    if payload.get('global_admin'):
        return
    current = instances.current()
    if selected() == 'all' or current is None or payload.get('instance_id') != current.id or not current.enabled:
        raise cherrypy.HTTPError(403, 'Sign in to this Emby instance to continue.')


def display_instances(login):
    registry = instances.registry
    if not registry:
        return []
    if login.get('global_admin') or not tautullby.AUTH_ENABLED:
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
