"""Local media object adapter for the legacy exporter and playlist tables.

The bundled object parser consumes XML generated locally by the Emby adapter.
All network traffic is handled by the configured Emby connection.
"""

import re
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

from plexapi.exceptions import NotFound
from plexapi.server import PlexServer

import plexpy
from plexpy import pmsconnect
from plexpy.emby_server import container


def initialize_plexapi():
    """Retain the application startup hook for the legacy object parser."""


class EmbyObjects(PlexServer):
    def __init__(self, client):
        self.client = client
        super().__init__(baseurl=client.url, token='', timeout=plexpy.CONFIG.PMS_TIMEOUT)

    def query(self, key, method=None, headers=None, params=None, timeout=None, **kwargs):
        parts = urlsplit(key)
        path = parts.path.rstrip('/')
        options = {key: values[-1] for key, values in parse_qs(parts.query).items()}
        options.update(params or {})
        headers = headers or {}
        start = headers.get('X-Plex-Container-Start', '0')
        size = headers.get('X-Plex-Container-Size', '100')
        client = self.client

        if not path:
            return container(machineIdentifier=plexpy.CONFIG.PMS_IDENTIFIER,
                             friendlyName=plexpy.CONFIG.PMS_NAME, version=plexpy.CONFIG.PMS_VERSION,
                             platform=plexpy.CONFIG.PMS_PLATFORM)
        if path in ('/library', '/library/sections'):
            data = client.get_libraries_list()
            return ElementTree.fromstring(data) if data else container(size=0)

        section = re.fullmatch(r'/library/sections/(\d+)/(all|collections)', path)
        item = re.fullmatch(r'/library/(?:metadata|collections)/([0-9,]+)(?:/(\w+))?', path)
        playlist = re.fullmatch(r'/playlists(?:/(\d+)(?:/items)?)?', path)
        if section:
            mode = section[2]
            media_type = options.get('type')
            sort_type = '&type=' + str(media_type) if media_type else ''
            data = client.get_library_list(section[1], list_type=mode, start=start, count=size,
                                           sort_type=sort_type)
        elif item:
            key, action = item.groups()
            if not action:
                data = client.get_metadata(key)
            elif action in ('children', 'items'):
                data = client.get_metadata_children(key, collection='/collections/' in path)
            elif action in ('allLeaves', 'all'):
                data = client.get_metadata_grandchildren(key)
            else:
                data = self._resources(key, action)
        elif playlist and playlist[1]:
            data = (client.get_playlist_items(playlist[1]) if path.endswith('/items')
                    else client.get_metadata(playlist[1]))
        elif playlist:
            data = self._playlists(start, size, options)
        else:
            data = None

        return ElementTree.fromstring(data) if data else container(size=0)

    def _playlists(self, start, size, options):
        client = self.client
        data = client._get('/Items', IncludeItemTypes='Playlist', Recursive='true',
                           SearchTerm=options.get('title'), Fields='DateCreated,Overview',
                           StartIndex=start, Limit=size)
        root = container(size=0, totalSize=0)
        if isinstance(data, dict):
            for item in data.get('Items', []):
                xml = client.get_metadata(str(item['Id']))
                if not xml:
                    continue
                node = ElementTree.fromstring(xml).find('Playlist')
                if node is not None and (not options.get('playlistType')
                                         or node.get('playlistType') == options['playlistType']):
                    root.append(node)
            root.set('size', str(len(root)))
            root.set('totalSize', str(data.get('TotalRecordCount', len(root))))
        return ElementTree.tostring(root, encoding='utf-8')

    def _resources(self, key, action):
        kinds = {'posters': ('Poster', 'Primary'), 'arts': ('Art', 'Backdrop'),
                 'logos': ('Logo', 'Logo'), 'squareArts': ('SquareArt', 'Thumb')}
        root = container(size=0)
        if action in kinds:
            kind, image_type = kinds[action]
            images = self.client._get('/Items/{}/Images'.format(key)) or []
            for image in images:
                if image.get('ImageType') == image_type:
                    path = '/Items/{}/Images/{}'.format(key, image_type)
                    attrs = {'key': path, 'ratingKey': path, 'selected': 1, 'provider': 'emby'}
                    attrs['type'] = kind.lower()
                    root.append(container('Photo', **attrs))
                    break
            root.set('size', str(len(root)))
        return ElementTree.tostring(root, encoding='utf-8')

    def url(self, key, includeToken=False):
        # Resource downloads use the Emby client directly so tokens stay in headers.
        if key and key.startswith(('/Items/', '/Users/')):
            return self.client.api_url + key
        return super().url(key, includeToken=False)


class EmbyLibrary:
    def __init__(self, server, section_id):
        self._server = server
        self.key = str(section_id)
        library = next((row for row in server.client.get_server_children().get('libraries_list', [])
                        if str(row['section_id']) == self.key), None)
        if not library:
            raise NotFound('Invalid library section: {}'.format(section_id))
        self.title = library['section_name']
        self.type = library['section_type']

    def all(self):
        return self._server.fetchItems('/library/sections/{}/all'.format(self.key))

    def collections(self):
        return self._server.fetchItems('/library/sections/{}/collections'.format(self.key))

    def playlists(self):
        media_type = {'artist': 'audio', 'photo': 'photo'}.get(self.type, 'video')
        return self._server.playlists(playlistType=media_type, sectionId=self.key)


class Plex:
    def __init__(self, url=None, token=None):
        self.PlexServer = EmbyObjects(pmsconnect.PmsConnect(url=url, token=token))

    def get_library(self, section_id):
        return EmbyLibrary(self.PlexServer, section_id)

    def get_library_items(self, section_id):
        return self.get_library(section_id).all()

    def get_item(self, rating_key):
        return self.PlexServer.fetchItem('/library/metadata/{}'.format(rating_key))
