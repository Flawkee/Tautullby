# -*- coding: utf-8 -*-

#  This file is part of Tautullby.
#
#  Tautullby is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Tautullby is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Tautullby.  If not, see <http://www.gnu.org/licenses/>.


# https://github.com/cherrypy/tools/blob/master/AuthenticationAndAccessRestrictions
# Form based authentication for CherryPy. Requires the
# Session tool to be loaded.

from datetime import datetime, timedelta, timezone
from hmac import compare_digest
from urllib.parse import urlencode

import cherrypy
from hashing_passwords import check_hash
import jwt

import tautullby
from tautullby import instance_web, instances
from tautullby import logger, migration
from tautullby.database import MonitorDatabase
from tautullby.emby_users import is_emby_user_id
from tautullby.helpers import hash_pms_uuid, timestamp
from tautullby.session import generate_csrf_token
from tautullby.users import Users, refresh_users
from tautullby.emby_accounts import EmbyAccounts

# Monkey patch SameSite support into cookies.
# https://stackoverflow.com/a/50813092
try:
    from http.cookies import Morsel
except ImportError:
    from Cookie import Morsel
Morsel._reserved[str('samesite')] = str('SameSite')

JWT_ALGORITHM = 'HS256'
JWT_COOKIE_NAME = 'tautullby_token_'


def emby_user_login(username, password):
    emby_user = EmbyAccounts().authenticate_user(username, password)
    if not emby_user:
        return None

    user_data = Users()
    user_id = str(emby_user['user_id'])
    user_details = user_data.get_details(user_id=user_id)
    if user_id != str(user_details['user_id']):
        logger.warn("Tautullby WebAuth :: Emby user '%s' is not a Tautullby user.", emby_user['username'])
        return None

    if tautullby.CONFIG.HTTP_EMBY_ADMIN and emby_user['is_admin'] and user_details['is_admin']:
        user_details['native_id'] = emby_user['native_id']
        return user_details, 'admin'

    if (not tautullby.CONFIG.ALLOW_GUEST_ACCESS or not user_details['allow_guest']
            or user_details['deleted_user'] or user_details['is_archived']):
        logger.warn("Tautullby WebAuth :: Guest access is not allowed for user '%s'.", user_details['username'])
        return None

    # Re-read the server's access policy before creating the guest session.
    if not refresh_users():
        return None
    user_details = user_data.get_user_details(user_id=user_id)
    if (not user_details or not user_details['is_active'] or not user_details['allow_guest']
            or user_details['deleted_user'] or user_details['is_archived']):
        return None

    try:
        result = MonitorDatabase().action(
            "UPDATE users SET server_token = ? WHERE user_id = ?",
            [emby_user['server_token'], user_details['user_id']],
        )
    except Exception:
        logger.exception("Tautullby WebAuth :: Unable to register user '%s' in the database.", user_details['username'])
        return None
    if not result:
        return None

    user_details['native_id'] = emby_user['native_id']
    return user_details, 'guest'


def tautullby_login_disabled():
    """Return True when Allow Tautullby Login is off, Allow Emby Admin is on and the setup wizard is done."""
    return bool(not tautullby.CONFIG.ALLOW_TAUTULLBY_LOGIN
                and tautullby.CONFIG.HTTP_EMBY_ADMIN
                and tautullby.CONFIG.FIRST_RUN_COMPLETE
                and (not instances.registry or instances.registry.data['grants']))


def check_credentials(username=None, password=None, token=None, admin_login='0', emby_login='0'):
    """Verifies credentials for username and password.
    Returns True and the user group on success or False and no user group"""

    if token or emby_login not in ('0', '1'):
        return False, None, None

    emby_login = emby_login == '1'

    if not emby_login and username and password and not tautullby_login_disabled():
        if tautullby.CONFIG.HTTP_PASSWORD:
            user_details = {'user_id': None, 'username': username}
            if username == tautullby.CONFIG.HTTP_USERNAME and check_hash(password, tautullby.CONFIG.HTTP_PASSWORD):
                return True, user_details, 'admin'

    if emby_login and instances.current() and not instances.current().enabled:
        return False, None, None

    if emby_login and username and password is not None and (
        tautullby.CONFIG.HTTP_EMBY_ADMIN or (admin_login != '1' and tautullby.CONFIG.ALLOW_GUEST_ACCESS)
    ):
        login = emby_user_login(username, password)
        if login is not None:
            return True, login[0], login[1]

    return False, None, None


def jwt_cookie_name():
    return f"{JWT_COOKIE_NAME}{hash_pms_uuid()}"


def get_jwt_token():
    jwt_token = cherrypy.request.cookie.get(jwt_cookie_name())
    if jwt_token is None:
        jwt_token = cherrypy.request.cookie.get(migration.OLD_COOKIE_PREFIX + hash_pms_uuid())

    if jwt_token:
        return jwt_token.value


def decode_jwt_token():
    token = get_jwt_token()
    if token:
        try:
            return jwt.decode(token, tautullby.CONFIG.JWT_SECRET, leeway=timedelta(seconds=10),
                              algorithms=[JWT_ALGORITHM])
        except (jwt.DecodeError, jwt.ExpiredSignatureError):
            return None


def check_jwt_token():
    payload = decode_jwt_token()
    if not payload:
        return None
    registry = instances.registry
    source = (registry.get(payload.get('instance_id') or registry.primary.id) if registry else None)
    if registry and (source is None or (payload.get('user_id') and not source.enabled)):
        return None
    with instances.scope(source):
        if not Users().get_user_login(jwt_token=get_jwt_token()):
            return None
        if is_emby_user_id(payload.get('user_id')):
            details = Users().get_user_details(user_id=payload['user_id'])
            if not details or not details['is_active'] or details['is_archived'] or details['deleted_user']:
                return None
            if payload['user_group'] == 'guest' and (
                not tautullby.CONFIG.ALLOW_GUEST_ACCESS or not details['allow_guest']
            ):
                return None
            if payload['user_group'] == 'admin' and (
                not tautullby.CONFIG.HTTP_EMBY_ADMIN or not details['is_admin']
            ):
                return None
    if registry:
        payload['instance_id'] = source.id
        payload['global_admin'] = payload['user_group'] == 'admin' and (
            not payload.get('user_id') or registry.is_promoted(source, payload.get('emby_user_id')))
    return payload


def check_auth(*args, **kwargs):
    """A tool that looks in config for 'auth.require'. If found and it
    is not None, a login is required and the entry is evaluated as a list of
    conditions that the user must fulfill"""
    conditions = cherrypy.request.config.get('auth.require', None)
    if conditions is not None:
        payload = check_jwt_token()

        if payload:
            cherrypy.request.login = payload
            instance_web.authorize_session(payload)
            if (instances.registry and conditions and payload.get('user_group') == 'admin'
                    and not payload.get('global_admin')
                    and instance_web.endpoint() not in instance_web.INSTANCE_ADMIN_ROUTES):
                raise cherrypy.HTTPError(403, 'Only a Tautullby administrator can use this setting.')

            for condition in conditions:
                # A condition is just a callable that returns true or false
                if not condition():
                    raise cherrypy.HTTPRedirect(tautullby.HTTP_ROOT)

        else:
            if cherrypy.request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                raise cherrypy.HTTPError(401)
            
            request = cherrypy.request
            destination = request.path_info
            if request.query_string:
                destination += '?' + request.query_string
            query = {'redirect_uri': destination}
            if getattr(request, 'emby_explicit', False) and instance_web.selected() != 'all':
                query['instance_id'] = instance_web.selected()
            raise cherrypy.HTTPRedirect(tautullby.HTTP_ROOT + 'auth/logout?' + urlencode(query))


def requireAuth(*conditions):
    """A decorator that appends conditions to the auth.require config
    variable."""
    def decorate(f):
        if not hasattr(f, '_cp_config'):
            f._cp_config = dict()
        if 'auth.require' not in f._cp_config:
            f._cp_config['auth.require'] = []
        f._cp_config['auth.require'].extend(conditions)
        return f
    return decorate


# Conditions are callables that return True
# if the user fulfills the conditions they define, False otherwise
#
# They can access the current username as cherrypy.request.login
#
# Define those at will however suits the application.

def member_of(user_group):
    return lambda: cherrypy.request.login and cherrypy.request.login['user_group'] == user_group


def name_is(user_name):
    return lambda: cherrypy.request.login and cherrypy.request.login['user'] == user_name


# These might be handy

def any_of(*conditions):
    """Returns True if any of the conditions match"""
    def check():
        for c in conditions:
            if c():
                return True
        return False
    return check


# By default all conditions are required, but this might still be
# needed if you want to use it inside of an any_of(...) condition
def all_of(*conditions):
    """Returns True if all of the conditions match"""
    def check():
        for c in conditions:
            if not c():
                return False
        return True
    return check


def check_rate_limit(ip_address):
    monitor_db = MonitorDatabase()
    result = monitor_db.select("SELECT timestamp, success FROM user_login "
                               "WHERE ip_address = ? "
                               "AND timestamp >= ( "
                               "SELECT CASE WHEN MAX(timestamp) IS NULL THEN 0 ELSE MAX(timestamp) END "
                               "FROM user_login WHERE ip_address = ? AND success = 1) "
                               "ORDER BY timestamp DESC",
                               [ip_address, ip_address])

    try:
        last_timestamp = result[0]['timestamp']
    except IndexError:
        last_timestamp = 0

    try:
        last_success = max(login['timestamp'] for login in result if login['success'])
    except ValueError:
        last_success = 0

    max_timestamp = max(last_success, last_timestamp - tautullby.CONFIG.HTTP_RATE_LIMIT_ATTEMPTS_INTERVAL)
    attempts = [login for login in result if login['timestamp'] >= max_timestamp and not login['success']]

    if len(attempts) >= tautullby.CONFIG.HTTP_RATE_LIMIT_ATTEMPTS:
        return max(last_timestamp - (timestamp() - tautullby.CONFIG.HTTP_RATE_LIMIT_LOCKOUT_TIME), 0)


def check_csrf_token():
    if cherrypy.request.path_info.startswith('/api'):
        return

    if (
        cherrypy.request.path_info.startswith('/auth/signin')
        and (apikey := cherrypy.request.headers.get('X-Api-Key'))
        and compare_digest(apikey, tautullby.CONFIG.API_KEY)
    ):
        return

    if cherrypy.request.method not in ('POST', 'PUT', 'DELETE'):
        return

    session_token = cherrypy.session.get('_csrf_token')
    header_token = cherrypy.request.headers.get('X-CSRF-Token')
    if not session_token or not header_token or not header_token.isascii() or not compare_digest(session_token, header_token):
        logger.error("Tautullby WebAuth :: CSRF token validation failed for %s", cherrypy.request.path_info)
        if cherrypy.request.path_info == '/auth/signin':
            cherrypy.response.headers['X-CSRF-Token-Invalid'] = '1'
        raise cherrypy.HTTPError(403)


# Controller to provide login and logout actions

class AuthController(object):

    def check_auth_enabled(self):
        if not tautullby.CONFIG.HTTP_BASIC_AUTH and tautullby.CONFIG.HTTP_PASSWORD:
            return
        raise cherrypy.HTTPRedirect(tautullby.HTTP_ROOT)

    def on_login(self, username=None, user_id=None, user_group=None, success=False, emby=False,
                 expiry=None, jwt_token=None):
        """Called on successful login"""

        # Save login to the database
        ip_address = cherrypy.request.remote.ip
        host = cherrypy.request.base
        user_agent = cherrypy.request.headers.get('User-Agent')

        Users().set_user_login(user_id=user_id,
                               user=username,
                               user_group=user_group,
                               ip_address=ip_address,
                               host=host,
                               user_agent=user_agent,
                               success=success,
                               expiry=expiry,
                               jwt_token=jwt_token)

        if success:
            login_method = 'Emby' if emby else 'form'
            logger.info("Tautullby WebAuth :: %s user '%s' logged into Tautullby using %s login."
                        % (user_group.capitalize(), username, login_method))

    def on_logout(self, username, user_group, jwt_token=None):
        """Called on logout"""
        jwt_token = get_jwt_token()
        if jwt_token:
            registry = instances.registry
            payload = decode_jwt_token() or {}
            source = registry.get(payload.get('instance_id') or registry.primary.id) if registry else None
            with instances.scope(source):
                Users().clear_user_login_token(jwt_token=jwt_token)

        logger.info("Tautullby WebAuth :: %s user '%s' logged out of Tautullby." % (user_group.capitalize(), username))

    def get_loginform(self, redirect_uri=''):
        from tautullby.webserve import serve_template
        return serve_template(template_name="login.html", title="Login", redirect_uri=redirect_uri)

    @cherrypy.expose
    def index(self, *args, **kwargs):
        raise cherrypy.HTTPRedirect(tautullby.HTTP_ROOT + "auth/login")

    @cherrypy.expose
    def login(self, redirect_uri='', *args, **kwargs):
        self.check_auth_enabled()
        if not tautullby.CONFIG.FIRST_RUN_COMPLETE:
            cherrypy.response.headers['Cache-Control'] = 'no-store'
            cherrypy.response.headers['X-Tautullby-Setup-Required'] = '1'
        return self.get_loginform(redirect_uri=redirect_uri)

    @cherrypy.expose
    def logout(self, redirect_uri='', *args, **kwargs):
        self.check_auth_enabled()

        payload = check_jwt_token()
        if payload:
            self.on_logout(username=payload['user'],
                           user_group=payload['user_group'])

        jwt_cookie = jwt_cookie_name()
        for name in (jwt_cookie, migration.OLD_COOKIE_PREFIX + hash_pms_uuid()):
            cherrypy.response.cookie[name] = ''
            cherrypy.response.cookie[name]['max-age'] = 0
            cherrypy.response.cookie[name]['path'] = tautullby.HTTP_ROOT.rstrip('/') or '/'

        if tautullby.HTTP_ROOT != '/':
            # Also expire the JWT on the root path
            cherrypy.response.headers['Set-Cookie'] = jwt_cookie + '=""; max-age=0; path=/'

        cherrypy.request.login = None
        cherrypy.lib.sessions.expire()

        query = {'redirect_uri': redirect_uri} if redirect_uri else {}
        if getattr(cherrypy.request, 'emby_explicit', False) and instance_web.selected() != 'all':
            query['instance_id'] = instance_web.selected()
        raise cherrypy.HTTPRedirect(tautullby.HTTP_ROOT + 'auth/login' + ('?' + urlencode(query) if query else ''))

    @cherrypy.expose
    @cherrypy.tools.allow(methods=['POST'])
    @cherrypy.tools.json_out()
    def signin(self, username=None, password=None, token=None, remember_me='0', admin_login='0',
               emby_login='0', *args, **kwargs):
        ip_address = cherrypy.request.remote.ip
        rate_limit = check_rate_limit(ip_address)

        if rate_limit:
            logger.debug("Tautullby WebAuth :: Too many incorrect login attempts from '%s'." % ip_address,
                         extra={'keep_ip': bool(tautullby.CONFIG.LOG_LOGIN_IP)})
            error_message = {'status': 'error', 'message': 'Too many login attempts.'}
            cherrypy.response.status = 429
            cherrypy.response.headers['Retry-After'] = rate_limit
            return error_message

        error_message = {'status': 'error', 'message': 'Invalid credentials.'}

        valid_login, user_details, user_group = check_credentials(username=username,
                                                                  password=password,
                                                                  token=token,
                                                                  admin_login=admin_login,
                                                                  emby_login=emby_login)

        if valid_login:
            time_delta = timedelta(days=30) if remember_me == '1' else timedelta(minutes=60)
            expiry = datetime.now(tz=timezone.utc) + time_delta

            payload = {
                'user_id': user_details['user_id'],
                'user': user_details['username'],
                'user_group': user_group,
                'exp': expiry
            }

            if user_details.get('native_id'):
                payload['emby_user_id'] = user_details['native_id']

            registry = instances.registry
            item = (instances.current() if emby_login == '1' else registry.primary) if registry else None
            if item is not None:
                payload['instance_id'] = item.id
            jwt_token = jwt.encode(payload, tautullby.CONFIG.JWT_SECRET, algorithm=JWT_ALGORITHM)

            with instances.scope(item):
                self.on_login(username=user_details['username'],
                          user_id=user_details['user_id'],
                          user_group=user_group,
                          success=True,
                          emby=emby_login == '1',
                          expiry=expiry,
                          jwt_token=jwt_token)

            jwt_cookie = jwt_cookie_name()
            cherrypy.response.cookie[jwt_cookie] = jwt_token
            cherrypy.response.cookie[jwt_cookie]['max-age'] = int(time_delta.total_seconds())
            cherrypy.response.cookie[jwt_cookie]['path'] = tautullby.HTTP_ROOT.rstrip('/') or '/'
            cherrypy.response.cookie[jwt_cookie]['httponly'] = True
            cherrypy.response.cookie[jwt_cookie]['samesite'] = 'lax'

            if not cherrypy.session.locked:
                cherrypy.session.acquire_lock()
            cherrypy.session.regenerate()
            cherrypy.session['_csrf_token'] = generate_csrf_token()
            cherrypy.request.login = payload
            cherrypy.response.status = 200
            return {'status': 'success', 'token': jwt_token, 'uuid': hash_pms_uuid()}

        else:
            username = username or ''
            self.on_login(username=username)
            login_type = 'admin' if admin_login == '1' else 'user'
            logger.warn("Tautullby WebAuth :: Invalid %s login attempt from %r at IP '%s'." % (login_type, username, ip_address),
                        extra={'keep_ip': bool(tautullby.CONFIG.LOG_LOGIN_IP)})
            cherrypy.response.status = 401
            return error_message

    @cherrypy.expose
    @requireAuth()
    def redirect(self, redirect_uri='', *args, **kwargs):
        root = tautullby.HTTP_ROOT.rstrip('/')
        if redirect_uri.startswith(root):
            redirect_uri = redirect_uri[len(root):]
        redirect_uri = redirect_uri.replace('\\', '/')
        raise cherrypy.HTTPRedirect(tautullby.HTTP_ROOT + redirect_uri.strip('/ \t\r\n'))
