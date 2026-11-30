"""Media metadata used by exports, collection tables, and playlist tables."""

from datetime import datetime
from xml.etree import ElementTree

from tautullby import pmsconnect
from tautullby.emby_server import container


_COUNTS = frozenset("""
    DOVIBLCompatID DOVILevel DOVIProfile audioChannels bandwidth bitDepth bitrate channels
    childCount codedHeight codedWidth collectionMode collectionSort duration durationInSeconds
    end grandparentIndex height id index leafCount librarySectionID maxYear minYear parentIndex
    parentYear ratingCount refFrames samplingRate seasonCount size start streamType viewCount
    viewedLeafCount viewOffset width year
""".split())
_FLAGS = frozenset("""
    DOVIBLPresent DOVIELPresent DOVIPresent DOVIRPUPresent accessible canNormalizeLoudness
    collectionPublished default exists final forced has64bitOffsets hasThumbnail hasVoiceActivity
    hearingImpaired locked optimizedForStreaming selected smart visualImpaired
""".split())
_RATINGS = frozenset("aspectRatio audienceRating frameRate rating userRating".split())
_DATES = frozenset("addedAt lastRatedAt lastViewedAt originallyAvailableAt updatedAt".split())
_TAGS = {
    'chapters': 'Chapter', 'collections': 'Collection', 'countries': 'Country',
    'directors': 'Director', 'fields': 'Field', 'genres': 'Genre', 'guids': 'Guid',
    'labels': 'Label', 'markers': 'Marker', 'roles': 'Role', 'similar': 'Similar',
    'writers': 'Writer', 'reviews': 'Review', 'media': 'Media', 'parts': 'Part',
}


def _attribute(key, value):
    if key in _FLAGS:
        return value in ('1', 'true', 'True')
    if key in _COUNTS or key in ('ratingKey', 'parentRatingKey', 'grandparentRatingKey'):
        try:
            return int(value)
        except ValueError:
            # Emby IDs and resource keys are not always numeric.
            return value
    if key in _RATINGS:
        try:
            return float(value)
        except ValueError:
            return None
    if key in _DATES:
        try:
            return datetime.fromisoformat(value) if key == 'originallyAvailableAt' else datetime.fromtimestamp(int(value))
        except (ValueError, OverflowError, OSError):
            return None
    return value


class MediaAttributes:
    def __init__(self, node):
        self._node = node
        self.TAG = node.tag
        for key, value in node.attrib.items():
            setattr(self, key, _attribute(key, value))
        for name in _DATES.difference(node.attrib):
            setattr(self, name, None)

    def __getattr__(self, name):
        if name in _TAGS:
            values = [MediaAttributes(node) for node in self._node.findall(_TAGS[name])]
            setattr(self, name, values)
            return values
        raise AttributeError(name)

    def _streams(self, stream_type):
        return [MediaAttributes(node) for node in self._node.findall('Stream')
                if node.get('streamType') == stream_type]

    def videoStreams(self):
        return self._streams('1')

    def audioStreams(self):
        return self._streams('2')

    def subtitleStreams(self):
        return self._streams('3')


class MediaItem(MediaAttributes):
    def __init__(self, server, node):
        super().__init__(node)
        self._server = server
        # These fields are also read directly by the library tables.
        optional = (
            'art', 'childCount', 'collectionMode', 'collectionPublished', 'collectionSort', 'composite',
            'contentRating', 'duration', 'grandparentTitle', 'index', 'leafCount', 'librarySectionID',
            'librarySectionTitle', 'maxYear', 'minYear', 'parentIndex', 'parentTitle', 'playlistType',
            'smart', 'subtype', 'summary', 'thumb', 'titleSort',
        )
        for name in optional:
            if name not in node.attrib:
                setattr(self, name, None)

    @property
    def locations(self):
        return [part.file for media in self.media for part in media.parts if getattr(part, 'file', None)]

    def display_title(self):
        if self.type == 'episode':
            season_episode = f'S{self.parentIndex or 0:02d}E{self.index or 0:02d}'
            return f'{self.grandparentTitle} - {self.parentTitle} - ({season_episode}) {self.title}'
        if self.type == 'track':
            return f'{self.grandparentTitle} - {self.parentTitle} - {self.title}'
        if self.type in ('album', 'season'):
            return f'{self.parentTitle} - {self.title}'
        return self.title

    def _children(self, media_type=None, tag=None):
        items = self._server.parse(self._server.client.get_metadata_children(self.ratingKey))
        return [item for item in items if (media_type is None or item.type == media_type)
                and (tag is None or item.TAG == tag)]

    def seasons(self):
        return self._children('season')

    def episodes(self):
        if self.type == 'show':
            return self._server.parse(self._server.client.get_metadata_grandchildren(self.ratingKey))
        return self._children('episode')

    def albums(self):
        if self.type == 'photo':
            return self._children('photo', 'Directory')
        return self._children('album')

    def tracks(self):
        return self._children('track')

    def photos(self):
        return self._children('photo', 'Photo')

    def clips(self):
        return self._children('clip')

    def items(self):
        if self.type == 'playlist':
            xml = self._server.client.get_playlist_items(self.ratingKey)
        else:
            xml = self._server.client.get_metadata_children(self.ratingKey, collection=True)
        return self._server.parse(xml)

    def arts(self):
        return self._server.resources(self.ratingKey, 'arts')

    def posters(self):
        return self._server.resources(self.ratingKey, 'posters')

    def logos(self):
        return self._server.resources(self.ratingKey, 'logos')

    def squareArts(self):
        return self._server.resources(self.ratingKey, 'squareArts')

    def themes(self):
        return []

    def _image_url(self, name):
        path = getattr(self, name, None)
        return self._server.client.api_url + path if path and path.startswith('/Items/') else None

    @property
    def artUrl(self):
        return self._image_url('art')

    @property
    def thumbUrl(self):
        return self._image_url('thumb')

    @property
    def logoUrl(self):
        return self._image_url('logo')

    @property
    def squareArtUrl(self):
        return self._image_url('squareArt')

    @property
    def themeUrl(self):
        return None


class EmbyObjects:
    PAGE_SIZE = 100

    def __init__(self, client):
        self.client = client

    def parse(self, xml):
        if not xml:
            return []
        return [MediaItem(self, node) for node in ElementTree.fromstring(xml) if node.get('ratingKey')]

    def item(self, rating_key):
        items = self.parse(self.client.get_metadata(str(rating_key)))
        if not items:
            raise LookupError(f'Emby item {rating_key} was not found.')
        return items[0]

    def library_items(self, section_id, mode):
        start = 0
        items = []
        while True:
            xml = self.client.get_library_list(section_id, list_type=mode, start=start, count=self.PAGE_SIZE)
            if not xml:
                return items
            root = ElementTree.fromstring(xml)
            items.extend(MediaItem(self, node) for node in root if node.get('ratingKey'))
            count = int(root.get('size', len(root)))
            start += count
            if not count or start >= int(root.get('totalSize', start)):
                return items

    def playlists(self, playlist_type=None):
        items = []
        start = 0
        while True:
            data = self.client._get('/Items', IncludeItemTypes='Playlist', Recursive='true',
                                    Fields='DateCreated,Overview', StartIndex=start, Limit=self.PAGE_SIZE)
            if not isinstance(data, dict):
                return items
            page = data.get('Items', [])
            for entry in page:
                for item in self.parse(self.client.get_metadata(str(entry['Id']))):
                    if item.type == 'playlist' and (playlist_type is None or item.playlistType == playlist_type):
                        items.append(item)
            start += len(page)
            if not page or start >= data.get('TotalRecordCount', start):
                return items

    def resources(self, key, action):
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
        return [MediaAttributes(node) for node in root]



class EmbyLibrary:
    def __init__(self, server, section_id):
        self._server = server
        self.key = str(section_id)
        library = next((row for row in server.client.get_server_children().get('libraries_list', [])
                        if str(row['section_id']) == self.key), None)
        if not library:
            raise LookupError(f'Invalid Emby library section: {section_id}')
        self.title = library['section_name']
        self.type = library['section_type']

    def all(self):
        return self._server.library_items(self.key, 'all')

    def collections(self):
        return self._server.library_items(self.key, 'collections')

    def playlists(self):
        media_type = {'artist': 'audio', 'photo': 'photo'}.get(self.type, 'video')
        return self._server.playlists(playlist_type=media_type)


class MediaLibrary:
    def __init__(self, url=None, token=None):
        self.server = EmbyObjects(pmsconnect.PmsConnect(url=url, token=token))

    def get_library(self, section_id):
        return EmbyLibrary(self.server, section_id)

    def get_item(self, rating_key):
        return self.server.item(rating_key)
