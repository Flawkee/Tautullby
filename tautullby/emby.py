"""HTTP transport for the configured Emby server and legacy response formatting."""

from time import monotonic
from urllib.parse import urlsplit, urlunsplit
from xml.etree import ElementTree

import requests

import tautullby
from tautullby import helpers, instances, logger
from tautullby.http_handler import _session


def server_url(hostname, port, ssl=False):
    host = str(hostname or '').strip()
    if not host or any(c in host for c in '/?#@\\'):
        return ''
    if ':' in host and not host.startswith('['):
        host = '[' + host + ']'
    try:
        port = int(port)
    except (TypeError, ValueError):
        return ''
    if not 1 <= port <= 65535:
        return ''
    return '{}://{}:{}'.format('https' if ssl else 'http', host, port)


def configured_url():
    config = tautullby.CONFIG
    return (config.PMS_URL_OVERRIDE or config.PMS_URL
            or server_url(config.PMS_IP, config.PMS_PORT, bool(config.PMS_SSL)))


def matches_instance(client, fresh=False):
    item = instances.current()
    if item is None or not item.record['emby_id']:
        return True
    expected = item.record['emby_id'].casefold()
    cached = item.runtime.get('identity_check')
    now = monotonic()
    if not fresh and cached and cached[0] == client.url and now < cached[1]:
        return cached[2]
    info = client._json(client.request('/System/Info/Public', token=''))
    identifier = str((info or {}).get('Id') or '').casefold()
    matches = identifier == expected
    if identifier and not matches and (not cached or cached[2]):
        logger.error('The Emby URL now identifies a different server. Update this instance or add the new server separately.')
    item.runtime['identity_check'] = (client.url, monotonic() + (30 if matches else 10), matches)
    return matches


class EmbyClient:
    def __init__(self, url=None, token=None, verify=None, **kwargs):
        self.managed = url is None
        url = configured_url() if url is None else url
        self.url = (url or '').rstrip('/')
        self.verify = bool(tautullby.CONFIG.VERIFY_SSL_CERT) if verify is None else bool(verify)
        self.token = tautullby.CONFIG.PMS_TOKEN if token is None else token
        # Keep user-auth requests tied to the same server and identify the app
        # independently of whatever compatibility headers the caller used.
        self.client_id = tautullby.CONFIG.PMS_CLIENT_ID or tautullby.CONFIG.PMS_UUID or 'tautullby'
        try:
            parts = urlsplit(self.url)
            if parts.scheme in ('http', 'https') and parts.hostname and not (
                    parts.username or parts.password or parts.query or parts.fragment):
                path = parts.path.rstrip('/')
                if not path.lower().endswith('/emby'):
                    path += '/emby'
                self.api_url = urlunsplit((parts.scheme, parts.netloc, path, '', ''))
            else:
                self.api_url = ''
        except ValueError:
            self.api_url = ''

    def request(self, path, method='GET', data=None, params=None, token=None):
        if not self.api_url or not path.startswith('/') or path.startswith('//'):
            return None
        if self.managed and path != '/System/Info/Public' and not matches_instance(self):
            return None

        token = self.token if token is None else token
        headers = {
            'Accept': 'application/json',
            'Authorization': (
                'Emby Client="Tautullby", Device="Tautullby", '
                'DeviceId="{}", Version="{}"'.format(self.client_id, tautullby.common.RELEASE)
            )
        }
        if token:
            headers['X-Emby-Token'] = token

        try:
            return _session.request(
                method, self.api_url + path, params=params, json=data, headers=headers,
                timeout=tautullby.CONFIG.PMS_TIMEOUT, verify=self.verify,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            logger.debug("Emby request %s %s failed (%s).", method, path, type(exc).__name__)
            return None

    def _json(self, response):
        if response is not None and 200 <= response.status_code < 300:
            if not response.content:
                return {}
            try:
                return response.json()
            except ValueError:
                logger.debug("Emby returned an invalid JSON response.")
        return None

    def _get(self, path, **params):
        return self._json(self.request(path, params=params))

    def _post(self, path, data=None, **params):
        return self._json(self.request(path, method='POST', data=data, params=params))

    def check_token(self):
        if not self.token:
            return False
        response = self.request('/System/Info')
        if response is None:
            return None
        if response.status_code in (401, 403):
            return False
        info = self._json(response)
        return True if isinstance(info, dict) and info.get('Id') else None

    @staticmethod
    def _format(root, output_format):
        if root is None:
            return None
        if not isinstance(root, ElementTree.Element):
            raise TypeError('Expected an XML element')
        data = ElementTree.tostring(root, encoding='utf-8')
        if output_format == 'xml':
            return helpers.parse_xml(data)
        if output_format == 'dict':
            return helpers.convert_xml_to_dict(data)
        if output_format == 'json':
            return helpers.convert_xml_to_json(data)
        if output_format == 'text':
            return data.decode('utf-8')
        return data
