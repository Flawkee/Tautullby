"""The newsletter preview hashes local images and uploads nothing.

Images go to the image hosting service only when the newsletter is sent.
"""

import pytest

import tautullby
from tautullby import newsletter_delivery, newsletters, notification_handler, webserve

MOVIE = {'media_type': 'movie', 'rating_key': '10', 'title': 'Movie', 'thumb': '/thumb/10', 'art': '/art/10'}


@pytest.fixture
def imgur_newsletter(app_db, app_config, monkeypatch):
    app_config.HTTP_HOST = '127.0.0.1'
    app_config.NOTIFY_UPLOAD_POSTERS = 1
    uploads = []
    rendered = {}

    monkeypatch.setattr(newsletters.RecentlyAdded, '_get_sections',
                        lambda self: [{'section_id': 1, 'section_type': 'movie', 'section_name': 'Movies', 'agent': ''}])
    monkeypatch.setattr(newsletters.RecentlyAdded, '_get_recently_added', lambda self, media_type: [dict(MOVIE)])
    monkeypatch.setattr(notification_handler, 'get_img_info', lambda **kwargs: uploads.append(kwargs) or {})
    monkeypatch.setattr(notification_handler, 'set_hash_image_info', lambda **kwargs: 'hash')
    monkeypatch.setattr(newsletters, 'serve_template',
                        lambda template_name, **kwargs: (rendered.update(kwargs) or '', None))

    newsletter_id = newsletters.add_newsletter_config(agent_id=0)
    app_db.action("UPDATE newsletters SET newsletter_config = ? WHERE id = ?",
                  ['{"incl_libraries": ["1"]}', newsletter_id])

    return str(newsletter_id), uploads, rendered


def test_preview_does_not_upload_images(imgur_newsletter):
    newsletter_id, uploads, rendered = imgur_newsletter

    webserve.WebInterface().real_newsletter(newsletter_id=newsletter_id, preview='true')

    assert uploads == []
    assert rendered['preview'] is True
    assert rendered['data']['recently_added']['movie'][0]['thumb_hash'] == 'hash'


def test_full_newsletter_uploads_images(imgur_newsletter):
    newsletter_id, uploads, rendered = imgur_newsletter

    webserve.WebInterface().real_newsletter(newsletter_id=newsletter_id)

    assert uploads
    assert rendered['preview'] is False


@pytest.mark.parametrize('hosting, base_url, embedded', [
    (4, 'https://reports.example.test', True),
    (0, 'https://reports.example.test', False),
    (2, 'http://127.0.0.1:8181', False),
    (2, '', False),
])
def test_full_newsletter_embeds_posters_only_in_embed_mode(
        imgur_newsletter, app_config, monkeypatch, hosting, base_url, embedded):
    newsletter_id, uploads, rendered = imgur_newsletter
    app_config.NOTIFY_UPLOAD_POSTERS = hosting
    app_config.HTTP_BASE_URL = base_url
    fetched = []
    monkeypatch.setattr(newsletters.pmsconnect.PmsConnect, 'get_image',
                        lambda self, **kwargs: fetched.append(kwargs) or (b'poster', 'image/jpeg'))

    webserve.WebInterface().real_newsletter(newsletter_id=newsletter_id)

    movie = rendered['data']['recently_added']['movie'][0]
    assert movie['thumb_url'] == ('data:image/jpeg;base64,cG9zdGVy' if embedded else '')
    assert not movie['thumb_hash'] and not uploads
    assert [entry['img'] for entry in fetched] == ([MOVIE['thumb']] if embedded else [])


@pytest.mark.parametrize('base_url, path', [
    ('https://reports.example.test', '/tautullby/'),
    ('https://reports.example.test/tautullby/', '/tautullby/'),
    ('https://reports.example.test/custom/nested', '/custom/nested/'),
    ('https://reports.example.test/', '/'),
])
def test_public_links_use_the_configured_path(app_config, app_db, monkeypatch, base_url, path):
    app_config.HTTP_BASE_URL = base_url
    app_config.NOTIFY_UPLOAD_POSTERS = 2
    app_config.NEWSLETTER_SELF_HOSTED = 1
    monkeypatch.setattr(tautullby, 'HTTP_ROOT', '/tautullby/')

    expected = 'https://reports.example.test' + path
    assert newsletter_delivery.image_base() == expected + 'image/'
    assert newsletter_delivery.image_base(preview=True) == 'image/'
    assert newsletter_delivery.preferences_url({'token': 'sample'}, 1) == (
        expected + 'newsletter_preferences?token=sample&newsletter_id=1')
    report = newsletters.Newsletter()
    assert report.build_params()['newsletter_url'] == expected + 'newsletter/' + report.uuid
