"""Server-side Emby operations exposed through the existing monitoring API."""

import re
from urllib.parse import parse_qsl, quote, urlsplit
from xml.etree.ElementTree import Element, SubElement

import tautullby
from tautullby import common, session
from tautullby.emby import EmbyClient


_IMAGE_PATH = re.compile(
    r'/(Items|Users)/([A-Za-z0-9_-]+)/Images/'
    r'(Primary|Backdrop|Banner|Thumb|Logo|Art|Disc|Box|Screenshot|Thumbnail)(?:/(\d+))?'
)


def native_image_parts(image):
    if not isinstance(image, str):
        return None, {}
    parts = urlsplit(image) if image.startswith('/') and not image.startswith('//') else None
    if not parts or parts.scheme or parts.netloc or parts.fragment:
        return None, {}
    match = _IMAGE_PATH.fullmatch(parts.path)
    if not match:
        return None, {}
    query = parse_qsl(parts.query, keep_blank_values=True)
    params = dict(query)
    if len(query) != len(params):
        return None, {}
    if match[3] == 'Thumbnail':
        if match[1] != 'Items' or not re.fullmatch(r'\d{1,19}', params.get('PositionTicks', '')):
            return None, {}
        if set(params) - {'PositionTicks', 'MediaSourceId'}:
            return None, {}
        if 'MediaSourceId' in params and not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', params['MediaSourceId']):
            return None, {}
    elif query and (len(query) != 1 or query[0][0] != 'tag'
                    or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', query[0][1])):
        return None, {}
    return match, params


_COLLECTION_TYPES = {
    'movies': 'movie', 'tvshows': 'show', 'music': 'artist',
    'musicvideos': 'movie', 'homevideos': 'movie', 'photos': 'photo',
    'mixed': 'movie', 'boxsets': 'movie',
}


def container(tag='MediaContainer', **attrs):
    return Element(tag, {k: str(v) for k, v in attrs.items() if v is not None})


def add(parent, tag, **attrs):
    return SubElement(parent, tag, {k: str(v) for k, v in attrs.items() if v is not None})


class EmbyServer(EmbyClient):
    def __init__(self, url=None, token=None):
        self._guest_id = session.get_session_info().get('emby_user_id') if session.get_session_user_id() else None
        if token is None and session.get_session_user_id():
            from tautullby.users import Users

            token = Users().get_tokens(user_id=session.get_session_user_id()).get('server_token') or ''
        super().__init__(url=url, token=token)

    def _get(self, path, **params):
        if self._guest_id and path.startswith(('/Items', '/Artists', '/Playlists')):
            params['UserId'] = self._guest_id
        return super()._get(path, **params)

    def _libraries(self):
        if session.get_session_user_id():
            user = self._get('/Users/Me')
            if not user or not user.get('Id'):
                return None
            result = self._get('/Users/{}/Views'.format(quote(user['Id'], safe='')))
            if not isinstance(result, dict):
                return None
            return [dict(folder, ItemId=folder.get('Id')) for folder in result.get('Items', [])
                    if folder.get('CollectionType') not in ('playlists', 'livetv', 'channels')]
        folders = self._get('/Library/VirtualFolders')
        return folders if isinstance(folders, list) else None

    def get_libraries_list(self, output_format=''):
        libraries = self._libraries()
        if libraries is None:
            return None
        root = container(size=len(libraries), title1='Libraries')
        for folder in libraries:
            section_id = folder.get('ItemId') or folder.get('Id')
            if not section_id:
                continue
            photo_id = folder.get('PrimaryImageItemId') or section_id
            collection = folder.get('CollectionType') or 'mixed'
            agent = ('emby:homevideos' if collection in ('homevideos', 'musicvideos')
                     else 'emby:mixed' if collection == 'mixed' else 'emby')
            kwargs = {
                'key': section_id, 'type': _COLLECTION_TYPES.get(collection, 'movie'),
                'title': folder.get('Name', ''), 'agent': agent,
                'thumb': '/Items/{}/Images/Primary'.format(photo_id),
                'art': '/Items/{}/Images/Backdrop'.format(section_id),
            }
            add(root, 'Directory', **kwargs)
        root.set('size', str(len(root)))
        return self._format(root, output_format)

    def get_local_server_identity(self, output_format=''):
        info = self._get('/System/Info/Public')
        if not info or not info.get('Id'):
            return None
        root = container(size=0, machineIdentifier=info['Id'], version=info.get('Version'))
        return self._format(root, output_format)

    def get_server_list(self, output_format=''):
        info = self._get('/System/Info/Public')
        if not info or not info.get('Id'):
            return None
        parsed = urlsplit(self.url)
        root = container(size=1)
        add(root, 'Server', name=info.get('ServerName'), machineIdentifier=info['Id'],
            host=parsed.hostname, port=parsed.port or (443 if parsed.scheme == 'https' else 80),
            version=info.get('Version'))
        return self._format(root, output_format)

    def get_server_prefs(self, output_format=''):
        config = self._get('/System/Configuration')
        info = self._get('/System/Info/Public')
        if not isinstance(config, dict) or not isinstance(info, dict):
            return None
        settings = {
            **{key: value for key, value in config.items()
               if isinstance(value, (bool, int, float, str))},
            'FriendlyName': info.get('ServerName', ''),
            'PublishServerOnEmbyOnlineKey': bool(config.get('EnableRemoteAccess')),
            'ButlerUpdateChannel': '8' if config.get('SystemUpdateLevel') == 'Beta' else '0',
        }
        root = container(size=len(settings))
        for key, value in settings.items():
            add(root, 'Setting', id=key, value=int(value) if isinstance(value, bool) else value)
        return self._format(root, output_format)

    def get_server_response(self):
        info = self._get('/System/Info')
        config = self._get('/System/Configuration')
        if not info or not config:
            return None
        if not config.get('EnableRemoteAccess'):
            return {}
        remote = next(iter(info.get('RemoteAddresses') or []), None)
        local = next(iter(info.get('LocalAddresses') or []), self.url)
        def address(value):
            return urlsplit(value if isinstance(value, str) else (value or {}).get('Address', ''))
        remote = address(remote)
        local = address(local)
        return {
            'mapping_state': 'mapped' if remote.hostname else 'unknown',
            'mapping_error': '', 'sign_in_state': 'ok',
            'public_address': remote.hostname or '', 'public_port': remote.port or '',
            'private_address': local.hostname or '', 'private_port': local.port or '',
            'reason': '' if remote.hostname else 'Emby did not advertise a remote address',
        }

    def get_dvrs(self, output_format=''):
        config = self._get('/LiveTv/Info')
        if not isinstance(config, dict):
            return None
        devices = config.get('Services') or config.get('TunerHosts') or []
        root = container(size=len(devices))
        for device in devices:
            device_id = device.get('Id') or device.get('Name')
            add(root, 'Dvr', key=device_id, uuid=device_id,
                lineupTitle=device.get('Name'), epgIdentifier=device_id)
        return self._format(root, output_format)

    def terminate_session(self, session_key='', session_id='', message=''):
        from tautullby.activity_processor import ActivityProcessor

        activity = ActivityProcessor()
        if session_key:
            stream = activity.get_session_by_key(session_key=session_key)
            if stream and session_id:
                live = self.get_current_activity(session_key=session_key) or {}
                if session_id not in [row['session_id'] for row in live.get('sessions', [])]:
                    stream = None
        elif session_id:
            stream = activity.get_session_by_id(session_id=session_id)
        else:
            stream = None

        if not stream:
            return 'Invalid session_key ({}) or session_id ({})'.format(session_key, session_id)
        target = session_id or stream['session_id']
        if not target:
            return 'Missing session_id'
        response = self.get_sessions_terminate(target, message or 'The server owner has ended the stream.')
        if response is None:
            return False
        if getattr(response, 'status_code', 200) in (401, 403):
            return 'Emby rejected the remote-control command'
        return response.ok

    def get_sessions_terminate(self, session_id='', reason=''):
        if not session_id:
            return None
        target = '/Sessions/{}'.format(quote(str(session_id), safe=''))
        if reason:
            self._post(target + '/Message', data={'Header': common.PRODUCT, 'Text': reason})
        return self.request(target + '/Playing/Stop', method='POST')

    def get_sync_item(self, sync_id='', output_format=''):
        job = self._get('/Sync/Jobs/' + quote(str(sync_id), safe=''))
        item_id = (job or {}).get('ItemId')
        return self.get_metadata(item_id, output_format=output_format) if item_id else None

    def get_sync_transcode_queue(self, output_format=''):
        response = self._get('/Sync/Jobs')
        if not isinstance(response, dict):
            return None
        jobs = [job for job in response.get('Items', [])
                if job.get('Status') in ('Queued', 'Converting')]
        root = container(size=len(jobs))
        for job in jobs:
            add(root, 'TranscodeJob', id=job.get('Id'), title=job.get('Name'),
                status=job.get('Status'), progress=job.get('Progress'))
        return self._format(root, output_format)

    def get_image(self, img=None, width=1000, height=1500, opacity=None, background=None, blur=None,
                  img_format='png', clip=False, refresh=False, **kwargs):
        if not isinstance(img, str):
            return None
        match, image_params = native_image_parts(img)
        if match:
            img = match[0]
        if not match:
            # Retain old image-proxy query shapes for integrations passing a Emby-style item path.
            legacy = re.fullmatch(r'/library/metadata/([0-9]+)/(thumb|art|banner)(?:/\d+)?', img)
            if legacy:
                kind = {'thumb': 'Primary', 'art': 'Backdrop', 'banner': 'Banner'}[legacy[2]]
                img = '/Items/{}/Images/{}'.format(legacy[1], kind)
            else:
                return None
        elif match[3] == 'Thumbnail':
            image_params = self._emby_thumbnail_params(
                match[2], image_params['PositionTicks'], image_params.get('MediaSourceId'))
            if not image_params:
                return None
        params = {**image_params, 'MaxWidth': width or 1000, 'MaxHeight': height or 1500,
                  'Format': 'Jpg' if img_format.lower() in ('jpeg', 'jpg') else 'Png'}
        if opacity:
            params['ForegroundLayer'] = opacity
        if blur:
            params['Blur'] = blur
        if background:
            params['BackgroundColor'] = background
        response = self.request(img, params=params)
        if response is not None and response.ok and response.headers.get('Content-Type', '').startswith('image/'):
            return response.content, response.headers['Content-Type']
        return None

    def get_server_update_channel(self):
        channel = tautullby.CONFIG.PMS_UPDATE_CHANNEL
        if channel != 'emby':
            return channel
        info = self._get('/System/Info') or {}
        return 'beta' if info.get('SystemUpdateLevel') == 'Beta' else 'public'
