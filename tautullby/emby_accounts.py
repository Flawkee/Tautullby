"""Compatibility names for account, server, and download operations backed by Emby."""

from urllib.parse import quote, urlsplit

import tautullby
from tautullby import common, helpers, instances
from tautullby.emby import EmbyClient, configured_url, matches_instance, server_url
from tautullby.emby_server import add, container
from tautullby.emby_users import EmbyUsers, emby_user_id


def get_server_resources(return_presence=False, return_server=False, return_info=False, **kwargs):
    config = tautullby.CONFIG
    server = {
        'pms_name': helpers.pms_name(),
        'pms_version': config.PMS_VERSION,
        'pms_platform': config.PMS_PLATFORM,
        'pms_ip': config.PMS_IP,
        'pms_port': config.PMS_PORT,
        'pms_ssl': config.PMS_SSL,
        'pms_url': config.PMS_URL,
        'pms_url_manual': config.PMS_URL_MANUAL,
        'pms_identifier': config.PMS_IDENTIFIER,
        'pms_emby_premiere': config.PMS_EMBY_PREMIERE,
    }
    if return_info:
        return server

    server.update({k: v for k, v in kwargs.items() if k in server})
    server['pms_ssl'] = int(helpers.bool_true(server['pms_ssl']))
    server['pms_url_manual'] = int(helpers.bool_true(server['pms_url_manual']))
    url = server_url(server['pms_ip'], server['pms_port'], server['pms_ssl'])
    override = kwargs.get('pms_url_override', config.PMS_URL_OVERRIDE)
    server['pms_url'] = url
    destination = override or url
    use_key = not return_server or destination.rstrip('/') == configured_url().rstrip('/')
    client = EmbyAccounts(url=destination, token=None if use_key else '')
    if not return_server and not matches_instance(client, fresh=True):
        return 0 if return_presence else None
    info = client._get('/System/Info' if client.token else '/System/Info/Public')
    connected = isinstance(info, dict) and bool(info.get('Id'))
    item = instances.current()
    if (connected and not return_server and item and item.record['emby_id']
            and str(info['Id']).casefold() != item.record['emby_id'].casefold()):
        return 0 if return_presence else None
    if return_presence:
        return int(connected and bool(client.token))
    if connected:
        server.update(pms_name=info.get('ServerName') or server['pms_name'],
                      pms_identifier=(item.record['emby_id'] if item and not return_server
                                      and item.record['emby_id'] else info['Id']),
                      pms_version=info.get('Version', ''),
                      pms_platform=info.get('OperatingSystemDisplayName') or info.get('OperatingSystem', ''),
                      pms_is_remote=int(bool(info.get('RemoteAddresses') and not info.get('LocalAddresses'))),
                      pms_emby_premiere=int(client.get_emby_premiere_status()) if client.token else 0)
    if return_server:
        return server
    if connected and item and item.primary and client.token and instances.registry:
        instances.registry.identify_primary(info['Id'])
    config.process_kwargs(server)
    config.write()


def notify_token_expired():
    token = tautullby.CONFIG.PMS_TOKEN
    if not token:
        return
    valid = EmbyAccounts().check_token()
    if valid is False and tautullby.EMBY_ACCOUNTS_BAD_TOKEN != token:
        tautullby.EMBY_ACCOUNTS_BAD_TOKEN = token
        tautullby.NOTIFY_QUEUE.put({'notify_action': 'on_tokenexpired'})
    elif valid is True:
        tautullby.EMBY_ACCOUNTS_BAD_TOKEN = None


class EmbyAccounts(EmbyUsers, EmbyClient):
    def ping(self):
        return self.check_token()

    def get_server_token(self):
        return self.token if self.token and self.check_token() else None

    def get_emby_premiere_status(self):
        return bool((self._get('/Plugins/SecurityInfo') or {}).get('IsMBSupporter'))

    def discover(self, all_servers=False):
        info = self._get('/System/Info/Public')
        if not info or not info.get('Id'):
            return []
        base = urlsplit(self.url)
        port = str(base.port or (443 if base.scheme == 'https' else 80))
        return [{'clientIdentifier': info['Id'], 'httpsRequired': str(int(base.scheme == 'https')),
                 'ip': base.hostname, 'label': info.get('ServerName', ''), 'local': '1',
                 'port': port, 'value': base.hostname}]

    def get_emby_accounts_server_list(self, output_format=''):
        rows = self.discover()
        root = container(size=len(rows))
        info = (self._get('/System/Info/Public') or {}) if rows else {}
        for row in rows:
            add(root, 'Server', name=row['label'], machineIdentifier=row['clientIdentifier'],
                host=row['ip'], port=row['port'], version=info.get('Version'))
        return self._format(root, output_format)

    def get_emby_accounts_friends(self, output_format=''):
        users = self.get_full_users_list()
        if users is None:
            return None
        root = container('MediaContainer', size=len(users))
        for user in users:
            add(root, 'User', id=user.get('user_id'), title=user.get('username'),
                username=user.get('username'), email=user.get('email'), thumb=user.get('thumb'))
        return self._format(root, output_format)

    def get_emby_accounts_user_details(self, output_format=''):
        details = self._get('/Users/Me')
        if details is None:
            rows = self.get_full_users_list() or []
            administrators = [row for row in rows if row.get('is_admin')]
            if len(administrators) != 1:
                return None
            details = administrators[0]
        user_id = details.get('user_id') or emby_user_id(details.get('Id'))
        name = details.get('username') or details.get('Name')
        return self._format(container('user', id=user_id, username=name, title=name,
                                      email=details.get('email'), thumb=details.get('thumb')),
                            output_format)

    def get_devices_list(self):
        data = self._get('/Devices') or {}
        return [{'device_id': d.get('Id'), 'client_id': d.get('ReportedDeviceId'),
                 'name': d.get('Name'), 'product': d.get('AppName'), 'version': d.get('AppVersion'),
                 'last_seen': d.get('DateLastActivity')}
                for d in data.get('Items', [])]

    def get_synced_items(self, machine_id=None, client_id_filter=None, user_id_filter=None,
                         rating_key_filter=None, sync_id_filter=None, **kwargs):
        if machine_id and machine_id != tautullby.CONFIG.PMS_IDENTIFIER:
            return []
        data = self._get('/Sync/Jobs')
        if not isinstance(data, dict):
            return []
        rows = []
        for job in data.get('Items', []):
            job_id = str(job.get('Id', ''))
            user_id = emby_user_id(job.get('UserId'))
            device_id = job.get('TargetId', '')
            if ((client_id_filter and str(client_id_filter) != str(device_id))
                    or (user_id_filter and str(user_id_filter) != str(user_id))
                    or (sync_id_filter and str(sync_id_filter) != job_id)):
                continue
            result = self._get('/Sync/Jobs/' + quote(job_id, safe='') + '/Items') or {}
            items = result.get('Items', []) if isinstance(result, dict) else result
            for item in items:
                key = str(item.get('ItemId') or item.get('Id', ''))
                if rating_key_filter and str(rating_key_filter) != key:
                    continue
                rows.append({
                    'device_name': job.get('TargetName', ''), 'platform': '',
                    'username': job.get('UserName', ''), 'user_id': user_id,
                    'root_title': job.get('Name', ''), 'title': item.get('ItemName', ''),
                    'metadata_type': item.get('ItemType', ''), 'content_type': '',
                    'rating_key': key, 'state': item.get('Status', job.get('Status', '')),
                    'sync_id': job_id, 'client_id': device_id,
                    'item_count': job.get('ItemCount', len(items)),
                    'item_complete_count': job.get('SyncedItemCount', 0),
                    'total_size': item.get('Size', 0), 'failure_code': item.get('ErrorMessage', ''),
                    'downloaded': item.get('Status') == 'Synced',
                    'video_bitrate': '', 'audio_bitrate': '', 'photo_quality': '',
                    'video_quality': job.get('Quality', ''), 'audio_quality': '',
                })
        return rows

    def get_emby_accounts_sync_lists(self, machine_id='', output_format=''):
        rows = self.get_synced_items(machine_id=machine_id)
        root = container('SyncList', size=len(rows))
        for row in rows:
            add(root, 'SyncItem', id=row['sync_id'], title=row['title'],
                userID=row['user_id'], ratingKey=row['rating_key'], clientIdentifier=row['client_id'])
        return self._format(root, output_format)

    def delete_sync(self, client_id, sync_id):
        path = '/Sync/Jobs/' + quote(str(sync_id), safe='')
        job = self._get(path)
        if not job or str(job.get('TargetId')) != str(client_id):
            return False
        response = self.request(path, method='DELETE')
        return response is not None and response.ok

    def get_public_ip(self, output_format=''):
        info = self._get('/System/Info') or {}
        for address in info.get('RemoteAddresses') or []:
            address = address if isinstance(address, str) else address.get('Address', '')
            if urlsplit(address).hostname:
                return urlsplit(address).hostname
        return None

    def get_geoip_lookup(self, ip_address=''):
        # Emby has no geolocation service. Retain the response contract for callers.
        return None

    def get_emby_downloads(self, update_channel):
        return {'computer': {}, 'nas': {}, 'download_url': 'https://emby.media/download.html'}

    def get_emby_update(self):
        info = self._get('/System/Info')
        if not info or not info.get('Version'):
            return {}
        version = info['Version']
        if version != tautullby.CONFIG.PMS_VERSION:
            tautullby.CONFIG.PMS_VERSION = version
            tautullby.CONFIG.write()
        return {
            'update_available': bool(info.get('HasUpdateAvailable')),
            'platform': info.get('OperatingSystemDisplayName', info.get('OperatingSystem', '')),
            'version': info.get('UpdateVersion') or version,
            'download_url': 'https://emby.media/download.html',
            'release_date': '', 'requirements': '', 'extra_info': '',
            'changelog_added': '', 'changelog_fixed': '', 'label': '',
            'distro': '', 'distro_build': '',
        }
