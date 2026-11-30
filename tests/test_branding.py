from pathlib import Path
import struct
import zlib

import pytest

import tautullby
from tautullby import branding, newsletters
from tautullby.notifiers import EMAIL


def make_png(width=branding.LOGO_SIZE, height=branding.LOGO_SIZE):
    def chunk(kind, data):
        body = kind + data
        return struct.pack('>I', len(data)) + body + struct.pack('>I', zlib.crc32(body))

    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    pixels = (b'\0' + b'\x52\xb5\x4b' * width) * height
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header)
            + chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b''))


def test_logo_update_and_reset_preserve_the_active_logo_on_invalid_upload(tmp_path, monkeypatch):
    monkeypatch.setattr(tautullby, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(tautullby, 'HTTP_ROOT', '/tautullby/')
    assert not branding.web_logo_url()

    png = make_png()
    branding.save_logo(png)
    assert branding.web_logo_url().startswith('/tautullby/branding_logo?v=')
    assert branding.read_logo() == png
    for rejected, message in (
        (make_png(width=128), '256 × 256 pixels'),
        (png + bytes(branding.MAX_LOGO_BYTES), '65,536 bytes'),
        (png[:-1], 'valid PNG'),
        (b'<svg></svg>', 'valid PNG'),
    ):
        with pytest.raises(ValueError, match=message):
            branding.save_logo(rejected)
        assert branding.read_logo() == png

    branding.reset_logo()
    branding.reset_logo()
    assert not branding.web_logo_url()
    assert not branding.newsletter_logo()


@pytest.mark.parametrize('report, inline_styles', [
    (newsletters.RecentlyAdded, True),
    (newsletters.RecentlyAdded, False),
    (newsletters.MostWatched, True),
    (newsletters.ViewingRecap, True),
    (newsletters.CatchUp, True),
])
def test_newsletter_logo_is_embedded_in_html_and_mail(app_db, app_config, monkeypatch, report, inline_styles):
    monkeypatch.setattr(tautullby, 'PROG_DIR', str(Path(__file__).resolve().parents[1]))
    monkeypatch.setattr(tautullby, 'HTTP_ROOT', '/tautullby/')
    app_config.HTTP_HOST = '127.0.0.1'
    app_config.NEWSLETTER_INLINE_STYLES = inline_styles
    agent = report()
    if isinstance(agent, newsletters.RecentlyAdded):
        monkeypatch.setattr(agent, '_get_sections', lambda: [])
    elif isinstance(agent, newsletters.MostWatched):
        agent.source = []
        agent.coverage_start = None

    default = agent.generate_newsletter(preview=True)
    assert not agent.template_error
    assert 'images/newsletter/newsletter-logo.png' in default

    png = make_png()
    branding.save_logo(png)
    agent.is_preview = False
    branded = agent.generate_newsletter()
    assert not agent.template_error
    assert 'images/newsletter/newsletter-logo.png' not in branded
    assert branding.newsletter_logo() in branded
    message = EMAIL._newsletter_html(branded)
    html, image = message.get_payload()
    assert image.get_payload(decode=True) == png
    assert b'src="cid:' + image['Content-ID'][1:-1].encode('ascii') + b'"' in html.get_payload(decode=True)
