"""Tests for `share-image-v1` (0.5.292): share pictures (og:image, twitter:image) and the
apple-touch-icon are read whole, the way a link-preview robot or an iPhone reads them, and
`site_check static` fails one that can't be shown."""
from __future__ import annotations

import ast
import base64
import shutil
import struct
import time
import zlib
from pathlib import Path

import pytest

from app import share_image, site_check

REPO = Path(__file__).resolve().parents[2]
ORIGIN = "https://boatsnhoes.meme"
OG = "https://boatsnhoes.meme/assets/og-home.png?v=2"
Bad = share_image.BadShareImage

# Made with Pillow 13.0.0 (320 x 200, one orange colour), so the reader is tested on files
# real encoders write, not only on files these tests build by hand.
REAL = {
    'jpeg': (
        '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBQYFBAYGBQYHBwYIChAKCgkJChQODwwQFxQYGBcUFhYaHSUfGhsj'
        'HBYWICwgIyYnKSopGR8tMC0oMCUoKSj/2wBDAQcHBwoIChMKChMoGhYaKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgo'
        'KCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCj/wAARCADIAUADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAA'
        'AAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAk'
        'M2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKT'
        'lJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QA'
        'HwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdh'
        'cRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hp'
        'anN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk'
        '5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDZooor8gP1gKKKKACiiigAooooAKKKKACiiigAooooAKKKKACi'
        'iigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAoooo'
        'AKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACi'
        'iigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAoooo'
        'AKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACi'
        'iigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAoooo'
        'AKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACi'
        'iigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAoooo'
        'AKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACi'
        'iigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAoooo'
        'AKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACi'
        'iigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAoooo'
        'AKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACi'
        'iigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAoooo'
        'AKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACi'
        'iigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAoooo'
        'AKKKKACiiigAooooAKKKKAP/2Q=='
    ),
    'jpeg_progressive': (
        '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIs'
        'IxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy'
        'MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wgARCADIAUADASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAA'
        'AAT/xAAVAQEBAAAAAAAAAAAAAAAAAAAABv/aAAwDAQACEAMQAAABpE1RAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
        'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
        'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
        'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAf/8QAFBABAAAAAAAAAAAAAAAAAAAAkP/aAAgB'
        'AQABBQJ6P//EABQRAQAAAAAAAAAAAAAAAAAAAID/2gAIAQMBAT8BAn//xAAUEQEAAAAAAAAAAAAAAAAAAACA/9oA'
        'CAECAQE/AQJ//8QAFBABAAAAAAAAAAAAAAAAAAAAkP/aAAgBAQAGPwJ6P//EABQQAQAAAAAAAAAAAAAAAAAAAJD/'
        '2gAIAQEAAT8hej//2gAMAwEAAgADAAAAEPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPP'
        'PPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPP'
        'PPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPP'
        'PPPPPPPPPPPPPPPPPPPPPPPPPPPPPP/EABQRAQAAAAAAAAAAAAAAAAAAAID/2gAIAQMBAT8QAn//xAAUEQEAAAAA'
        'AAAAAAAAAAAAAACA/9oACAECAQE/EAJ//8QAFBABAAAAAAAAAAAAAAAAAAAAkP/aAAgBAQABPxB6P//Z'
    ),
    'gif': (
        'R0lGODdhQAHIAIEAAP94AAAAAAAAAAAAACwAAAAAQAHIAEAI/wABCBxIsKDBgwgTKlzIsKHDhxAjSpxIsaLFixgz'
        'atzIsaPHjyBDihxJsqTJkyhTqlzJsqXLlzBjypxJs6bNmzhz6tzJs6fPn0CDCh1KtKjRo0iTKl3KtKnTp1CjSp1K'
        'tarVq1izat3KtavXr2DDih1LtqzZs2jTql3Ltq3bt3Djyp1Lt67du3jz6t3Lt6/fv4ADCx5MuLDhw4gTK17MuLHj'
        'x5AjS55MubLly5gza97MubPnz6BDix5NurTp06hTq17NurXr17Bjy55Nu7bt27hz697Nu7fv38CDCx9OvLjx48iT'
        'K1/OvLnz59CjS59Ovbr169iza9/Ovbv37+DDi6MfT768+fPo06tfz769+/fw48ufT7++/fv48+vfz7+///8ABijg'
        'gAQWaOCBCCao4IIMNujggxBGKOGEFFZo4YUYZqjhhhx26OGHIIYo4ogklmjiiSimqOKKLLbo4oswxijjjDTWaOON'
        'OOao44489ujjj0AGKeSQRBZp5JFIJqnkkkw26eSTUEYp5ZRUVmnllVhmqeWWXHbp5ZdghinmmGSWGVZAADs='
    ),
    'webp_lossy': (
        'UklGRuYAAABXRUJQVlA4INoAAADwEQCdASpAAcgAPtFosVMoJiSioCgBABoJaW7hdrEQnAfgAAAUGOnIe+2TkPfg'
        'CAj4TRjc37Citi5OQ99snIe+2TkPfbJyHvtlAy8XJyHvtk5D32ych77ZOQ99snIe+2TkPfbMZae2TkPfbJyHvtk5'
        'D32ych77ZOQ99snIe/AEA99snIe+2TkPfbJyHvtk5D32ych77ZOP4AD+/f/H//kFpXLeAP//xDPR6l18zCIngzTz'
        'wzTzwzTzwzTz1eeHE9GKoAIAVkuFQZ0JuyXhAH0UyAQC1HSEIAAAAA=='
    ),
    'webp_lossless': (
        'UklGRiQAAABXRUJQVlA4TBcAAAAvP8ExAAdQvP5H/wMAivT/P0X0P/X/zwA='
    ),
    'webp_extended': (
        'UklGRg4BAABXRUJQVlA4WAoAAAAIAAAAPwEAxwAAVlA4INoAAADwEQCdASpAAcgAPtFosVMoJiSioCgBABoJaW7h'
        'drEQnAfgAAAUGOnIe+2TkPfgCAj4TRjc37Citi5OQ99snIe+2TkPfbJyHvtlAy8XJyHvtk5D32ych77ZOQ99snIe'
        '+2TkPfbMZae2TkPfbJyHvtk5D32ych77ZOQ99snIe/AEA99snIe+2TkPfbJyHvtk5D32ych77ZOP4AD+/f/H//kF'
        'pXLeAP//xDPR6l18zCIngzTzwzTzwzTzwzTz1eeHE9GKoAIAVkuFQZ0JuyXhAH0UyAQC1HSEIAAAAEVYSUYOAAAA'
        'TU0AKgAAAAgAAAAAAAA='
    ),
    'png_gray16': (
        'iVBORw0KGgoAAAANSUhEUgAAAUAAAADIEAAAAADs/7s0AAACEUlEQVR4Xu3UMREAIAADsYL/DcPI+CUx0OWvZ2+Q'
        'udkybAKk5QFJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQ'
        'lABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCU'
        'AEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQA'
        'SQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJ'
        'CZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJ'
        'kJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQ'
        'lABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCU'
        'AEkJkJQASQmQlABJCZCUAEkJkJQASQmQlABJCZCUAEkJkJQASX3mkgIjw6XAlwAAAABJRU5ErkJggg=='
    ),
}


def real(name: str) -> bytes:
    return base64.b64decode("".join(REAL[name]))


# ------------------------------------------------------------------ pictures built by hand

def part(name: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body) & 0xFFFFFFFF)


def ihdr(w: int, h: int, depth: int = 8, colour: int = 6, interlace: int = 0) -> bytes:
    return part(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, colour, 0, 0, interlace))


def rows(w: int, h: int, bits: int) -> bytes:
    return (b"\x00" + b"\x5a" * ((w * bits + 7) // 8)) * h


ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def png(w: int = 320, h: int = 200, depth: int = 8, colour: int = 6, interlace: int = 0,
        extra: bytes = b"", raw: bytes | None = None) -> bytes:
    bits = depth * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[colour]
    if raw is None:
        if interlace:
            raw = b""
            for x0, y0, dx, dy in ADAM7:
                pw = max(0, (w - x0 + dx - 1) // dx)
                ph = max(0, (h - y0 + dy - 1) // dy)
                if pw and ph:
                    raw += rows(pw, ph, bits)
        else:
            raw = rows(w, h, bits)
    plte = part(b"PLTE", b"\xff\x78\x00" * 2) if colour == 3 else b""
    return (b"\x89PNG\r\n\x1a\n" + ihdr(w, h, depth, colour, interlace) + plte + extra
            + part(b"IDAT", zlib.compress(raw)) + part(b"IEND", b""))


def jpeg(w: int = 320, h: int = 200, end: bytes = b"\xff\xd9", sof: bool = True) -> bytes:
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, h, w, 3) + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    sos = b"\xff\xda" + struct.pack(">HB", 12, 3) + b"\x01\x00\x02\x11\x03\x11\x00\x3f\x00"
    return (b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
            + (sof0 if sof else b"") + sos + b"\x12\x34\x56" * 20 + end)


def gif(w: int = 320, h: int = 200, trailer: bool = True, image: bool = True) -> bytes:
    desc = b"\x2c" + struct.pack("<HHHHB", 0, 0, w, h, 0) + b"\x02\x02\x44\x01\x00" if image else b""
    return b"GIF89a" + struct.pack("<HHBBB", w, h, 0x80, 0, 0) + b"\xff\x78\x00\x00\x00\x00" + desc + (
        b"\x3b" if trailer else b"")


def read(data: bytes) -> share_image.ShareImage:
    return share_image.read_bytes(data)


# ------------------------------------------------------------------ the real site

@pytest.mark.parametrize("name", ["og-home.png", "og-image.png", "apple-touch-icon.png"])
def test_the_real_site_pictures_read_whole(name):
    pic = share_image.read(REPO / "assets" / name)
    assert pic.kind == "png" and pic.mime == "image/png"
    assert (pic.width, pic.height) == ((180, 180) if "apple" in name else (1200, 630))


def test_the_real_site_passes_with_every_card_and_icon_read():
    result = site_check.static_check(REPO, origin=ORIGIN)
    fails = [c["detail"] for c in result["checks"] if c["status"] == "fail"]
    assert fails == [], fails
    cards = [c["detail"] for c in result["checks"] if c["name"] == "share-card" and c["status"] == "pass"]
    assert len(cards) >= 8 and all("/assets/og-home.png" in c for c in cards), cards
    assert not [c for c in result["checks"] if c["name"] == "touch-icon"]


# ------------------------------------------------------------------ the 10 breaks (BUILD-LOG)

def _copy_site(tmp_path: Path) -> Path:
    root = tmp_path / "copy"
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", "prototype", "node_modules"))
    return root


def _edit_pages(root: Path, old: str, new: str) -> None:
    hits = 0
    for page in root.glob("*.html"):
        text = page.read_text(encoding="utf-8")
        hits += text.count(old)
        page.write_text(text.replace(old, new), encoding="utf-8")
    assert hits, old


def _big_png() -> bytes:
    pad = b"\x00" * (6 * 1024 * 1024)
    return png(1200, 630, extra=part(b"teXt", pad))


BREAKS = {
    "twitter:image names a missing file": (
        lambda r: _edit_pages(r, f'name="twitter:image" content="{OG}"',
                              'name="twitter:image" content="https://boatsnhoes.meme/assets/og-hom.png?v=2"'),
        "twitter:image /assets/og-hom.png does not exist"),
    "twitter:image on another site over http": (
        lambda r: _edit_pages(r, f'name="twitter:image" content="{OG}"',
                              'name="twitter:image" content="http://elsewhere.example/x.png"'),
        "twitter:image must be a full https:// URL"),
    "og:image is the SVG next to it": (
        lambda r: _edit_pages(r, f'property="og:image" content="{OG}"',
                              'property="og:image" content="https://boatsnhoes.meme/assets/og-home.svg"'),
        "is an SVG drawing"),
    "PNG cut off half way": (
        lambda r: (r / "assets/og-home.png").write_bytes((r / "assets/og-home.png").read_bytes()[:91622]),
        "PNG is cut off"),
    "JPEG saved under the .png name": (
        lambda r: (r / "assets/og-home.png").write_bytes(jpeg(1200, 630)),
        "is a JPEG saved under a .png name"),
    "tiny picture": (
        lambda r: (r / "assets/og-home.png").write_bytes(png(120, 63)),
        "is 120 x 63 pixels; Facebook wants at least 200 x 200"),
    "picture over 5 MB": (
        lambda r: (r / "assets/og-home.png").write_bytes(_big_png()),
        "X won't show a card picture of 5 MB or more"),
    "one damaged byte": (
        lambda r: (r / "assets/og-home.png").write_bytes(
            (lambda d: d[:91622] + bytes([d[91622] ^ 0xFF]) + d[91623:])((r / "assets/og-home.png").read_bytes())),
        "is damaged (its checksum doesn't match)"),
    "apple-touch-icon is an SVG": (
        lambda r: _edit_pages(r, 'rel="apple-touch-icon" href="/assets/apple-touch-icon.png"',
                              'rel="apple-touch-icon" href="/assets/mark-orange.svg"'),
        "apple-touch-icon /assets/mark-orange.svg is an SVG drawing"),
    "og:image:type says JPEG": (
        lambda r: _edit_pages(r, '<meta property="og:image:width"',
                              '<meta property="og:image:type" content="image/jpeg">\n<meta property="og:image:width"'),
        "og:image:type saying image/jpeg but the picture is image/png"),
}


@pytest.mark.parametrize("name", list(BREAKS))
def test_each_break_fails_the_site_check_by_name(tmp_path, name):
    root = _copy_site(tmp_path)
    assert site_check.static_check(root, origin=ORIGIN)["ok"] is True  # the copy itself is fine
    edit, words = BREAKS[name]
    edit(root)
    result = site_check.static_check(root, origin=ORIGIN)
    fails = [c["detail"] for c in result["checks"] if c["status"] == "fail"]
    assert result["ok"] is False and any(words in f for f in fails), fails
    # a page whose card fails is never also called complete
    failed = {c.get("page") for c in result["checks"] if c["name"] == "share-card" and c["status"] == "fail"}
    assert not [c for c in result["checks"] if c["name"] == "share-card" and c["status"] == "pass"
                and c.get("page") in failed]


def test_the_card_names_both_pictures_when_they_differ(tmp_path):
    root = _copy_site(tmp_path)
    _edit_pages(root, f'name="twitter:image" content="{OG}"',
                'name="twitter:image" content="https://boatsnhoes.meme/assets/og-image.png"')
    result = site_check.static_check(root, origin=ORIGIN)
    assert result["ok"] is True
    assert any("/assets/og-home.png, /assets/og-image.png" in c["detail"] for c in result["checks"])


def test_an_empty_twitter_image_fails_and_a_missing_one_falls_back(tmp_path):
    root = _copy_site(tmp_path)
    _edit_pages(root, f'name="twitter:image" content="{OG}"', 'name="twitter:image" content=" "')
    fails = [c["detail"] for c in site_check.static_check(root, origin=ORIGIN)["checks"] if c["status"] == "fail"]
    assert any("twitter:image is empty" in f for f in fails), fails
    _edit_pages(root, '<meta name="twitter:image" content=" ">', "")
    assert site_check.static_check(root, origin=ORIGIN)["ok"] is True


def test_stated_size_and_type_are_checked_on_any_kind_and_type_ignores_case(tmp_path):
    root = _copy_site(tmp_path)
    (root / "assets/og.jpg").write_bytes(jpeg(1000, 630))
    _edit_pages(root, f'property="og:image" content="{OG}"', 'property="og:image" content="https://boatsnhoes.meme/assets/og.jpg"')
    fails = [c["detail"] for c in site_check.static_check(root, origin=ORIGIN)["checks"] if c["status"] == "fail"]
    assert any("og:image:width saying 1200 but the picture is 1000 wide" in f for f in fails), fails
    (root / "assets/og.jpg").write_bytes(jpeg(1200, 630))
    _edit_pages(root, '<meta property="og:image:width"', '<meta property="og:image:type" content="IMAGE/JPEG">\n<meta property="og:image:width"')
    assert site_check.static_check(root, origin=ORIGIN)["ok"] is True


def test_touch_icon_jpeg_under_png_name_fails_and_odd_size_is_a_note(tmp_path):
    root = _copy_site(tmp_path)
    (root / "assets/apple-touch-icon.png").write_bytes(jpeg(180, 180))
    fails = [c["detail"] for c in site_check.static_check(root, origin=ORIGIN)["checks"] if c["status"] == "fail"]
    assert any("apple-touch-icon" in f and "JPEG saved under a .png name" in f for f in fails), fails
    (root / "assets/apple-touch-icon.png").write_bytes(png(120, 100))
    result = site_check.static_check(root, origin=ORIGIN)
    assert result["ok"] is True
    assert any(c["name"] == "touch-icon" and c["status"] == "note" and "120 x 100" in c["detail"]
               for c in result["checks"])


def test_touch_icon_jpeg_under_jpg_name_still_fails_for_not_png(tmp_path):
    root = _copy_site(tmp_path)
    (root / "assets/icon.jpg").write_bytes(jpeg(180, 180))
    _edit_pages(root, 'href="/assets/apple-touch-icon.png"', 'href="/assets/icon.jpg"')
    fails = [c["detail"] for c in site_check.static_check(root, origin=ORIGIN)["checks"] if c["status"] == "fail"]
    assert any("iPhones and iPads want a PNG here" in f for f in fails), fails


# ------------------------------------------------------------------ the reader: good files

@pytest.mark.parametrize("name", list(REAL))
def test_files_real_encoders_wrote_read_right(name):
    pic = read(real(name))
    assert (pic.width, pic.height) == (320, 200)
    assert pic.kind == name.split("_")[0]


@pytest.mark.parametrize("depth,colour", [(1, 0), (2, 0), (4, 0), (8, 0), (16, 0), (8, 2), (16, 2),
                                          (1, 3), (2, 3), (4, 3), (8, 3), (8, 4), (16, 4), (8, 6), (16, 6)])
@pytest.mark.parametrize("interlace", [0, 1])
def test_every_png_colour_type_depth_and_interlace(depth, colour, interlace):
    for w, h in ((320, 200), (1, 1), (7, 3), (9, 17)):
        assert (read(png(w, h, depth, colour, interlace)).width, read(png(w, h, depth, colour, interlace)).height) == (w, h)


def test_unknown_extra_png_parts_and_apng_parts_are_fine():
    assert read(png(extra=part(b"tEXt", b"Comment\x00hi") + part(b"zzZz", b"x") + part(b"acTL", b"\0\0\0\1\0\0\0\0"))).width == 320


# ------------------------------------------------------------------ the reader: bad files

def test_every_cut_off_png_is_refused():
    data = png(64, 48, colour=2)
    for n in range(len(data)):
        with pytest.raises(Bad):
            read(data[:n])


def test_every_cut_off_jpeg_and_gif_is_refused():
    for data in (jpeg(), real("jpeg"), gif(), real("gif")):
        for n in range(len(data) - 1):
            with pytest.raises(Bad):
                read(data[:n])


def test_a_flipped_byte_anywhere_in_a_png_is_refused():
    data = png(40, 30, colour=2)
    for i in range(8, len(data)):
        with pytest.raises(Bad):
            read(data[:i] + bytes([data[i] ^ 0x01]) + data[i + 1:])


@pytest.mark.parametrize("data,words", [
    (b"\x89PNG\r\n\x1a\n", "cut off"),
    (b"\x89PNG\r\n\x1a\n" + part(b"IDAT", zlib.compress(b"x")) + part(b"IEND", b""), "doesn't start with its header"),
    (b"\x89PNG\r\n\x1a\n" + ihdr(4, 4) + ihdr(4, 4) + part(b"IEND", b""), "second header"),
    (b"\x89PNG\r\n\x1a\n" + ihdr(4, 4) + part(b"IEND", b""), "no picture data"),
    (png(4, 4)[:-12], "no end marker"),
    (png(4, 4) + b"junk", "bytes after its end marker"),
    (png(4, 4, extra=part(b"ZZZZ", b"")), "required part viewers don't know (ZZZZ)"),
    (png(0, 4, raw=b""), "0 x 4"),
    (png(9000, 4, raw=b""), "more than 8192"),
    (png(4, 4, raw=rows(4, 3, 32)), "cut off (51 of 68 bytes)"),
    (png(4, 4, raw=rows(4, 5, 32)), "bigger than its header"),
    (b"\x89PNG\r\n\x1a\n" + ihdr(4, 4) + part(b"IDAT", zlib.compress(rows(4, 4, 32))[:-6]) + part(b"IEND", b""), "cut off"),
    (b"\x89PNG\r\n\x1a\n" + ihdr(4, 4) + part(b"IDAT", b"not zlib at all") + part(b"IEND", b""), "doesn't unpack"),
    # every pixel there, but the packed data's own end (its checksum) missing
    (b"\x89PNG\r\n\x1a\n" + ihdr(4, 4) + part(b"IDAT", zlib.compress(rows(4, 4, 32))[:-4]) + part(b"IEND", b""),
     "stops part way through"),
    (b"\x89PNG\r\n\x1a\n" + ihdr(4, 4, depth=3, colour=2) + part(b"IEND", b""), "impossible colour type"),
    (b"\x89PNG\r\n\x1a\n" + ihdr(4, 4, colour=5) + part(b"IEND", b""), "impossible colour type"),
    (b"\x89PNG\r\n\x1a\n" + ihdr(4, 4, interlace=2) + part(b"IEND", b""), "unknown compression"),
    (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IH\x00R" + b"\x00" * 17, "invalid name"),
])
def test_broken_pngs_say_why(data, words):
    with pytest.raises(Bad) as exc:
        read(data)
    assert words in str(exc.value), str(exc.value)


def test_a_png_zip_bomb_stops_quickly_without_unpacking_it_all():
    # The header promises 10 x 10; the data unpacks to 200 MB.
    bomb = b"\x89PNG\r\n\x1a\n" + ihdr(10, 10) + part(b"IDAT", zlib.compress(b"\x00" * 200_000_000, 9)) + part(b"IEND", b"")
    start = time.monotonic()
    with pytest.raises(Bad, match="bigger than its header"):
        read(bomb)
    assert time.monotonic() - start < 2


def test_never_more_than_the_promised_picture_is_unpacked(monkeypatch):
    asked = []
    real_obj = zlib.decompressobj

    class Watch:
        def __init__(self):
            self.inner = real_obj()

        def decompress(self, data, max_length=0):
            asked.append(max_length)
            return self.inner.decompress(data, max_length)

        @property
        def eof(self):
            return self.inner.eof

    monkeypatch.setattr(share_image.zlib, "decompressobj", Watch)
    read(png(10, 10))
    assert asked == [10 * (1 + 40) + 1]


@pytest.mark.parametrize("data,words", [
    (jpeg(end=b""), "no end marker"),
    (jpeg(sof=False), "no size part"),
    (jpeg(0, 200), "0 x 200"),
    (b"\xff\xd8\xff\xd9", "cut off"),
    (b"\xff\xd8\xff\xd9\x01\x02\x03", "ends before any picture data"),
    (b"\xff\xd8\xff\xe0\x00\x01", "cut off"),
    (b"\xff\xd8\xff\xe0\x00\x04\x00\x00\x55\x55\x00\x00", "damaged"),
    (gif(trailer=False), "no end marker"),
    (gif(image=False), "no picture"),
    (gif(0, 5), "0 x 5"),
    (b"GIF89a\x01", "cut off"),
    (real("webp_lossy")[:-10], "cut off or has extra bytes"),
    (real("webp_lossy") + b"xx", "cut off or has extra bytes"),
    (b"RIFF\x0c\x00\x00\x00WEBPABCD\x00\x00\x00\x00", "no picture part"),
    (b"", "is empty"),
    (b"<?xml version='1.0'?><svg xmlns='http://www.w3.org/2000/svg'/>", "is an SVG drawing"),
    (b"  <svg viewBox='0 0 1 1'></svg>", "is an SVG drawing"),
    (b"<!DOCTYPE html><html><body>Not found</body></html>", "is a web page"),
    (b"version https://git-lfs.github.com/spec/v1\noid sha256:abc\n", "isn't a PNG, JPEG, GIF or WebP"),
    (b"BM" + b"\x00" * 60, "isn't a PNG, JPEG, GIF or WebP"),
])
def test_other_broken_or_wrong_files_say_why(data, words):
    with pytest.raises(Bad) as exc:
        read(data)
    assert words in str(exc.value), str(exc.value)


def test_over_five_mb_is_refused_by_file_and_by_bytes(tmp_path):
    big = tmp_path / "big.png"
    with open(big, "wb") as f:
        f.write(png(4, 4))
        f.truncate(share_image.MAX_BYTES + 10)
    with pytest.raises(Bad, match="5,242,890 bytes"):
        share_image.read(big)
    with pytest.raises(Bad, match="5 MB"):
        read(b"\x00" * (share_image.MAX_BYTES + 1))
    exact = png(4, 4)
    assert read(exact).size == len(exact)


def test_a_folder_or_missing_file_is_a_reason_not_a_crash(tmp_path):
    with pytest.raises(Bad, match="can't be read"):
        share_image.read(tmp_path)
    with pytest.raises(Bad, match="can't be read"):
        share_image.read(tmp_path / "gone.png")


# ------------------------------------------------------------------ card rules

def test_card_size_rules():
    def pic(w, h, kind="png"):
        return share_image.ShareImage(kind, w, h, 1000)
    assert share_image.card_problems(pic(1200, 630), "/a.png", "summary_large_image") == []
    assert share_image.card_problems(pic(200, 200), "/a.png", "summary") == []
    assert share_image.card_problems(pic(250, 250), "/a.png", "SUMMARY_LARGE_IMAGE ")[0].startswith("is 250 x 250 pixels; X's large")
    assert "Facebook" in share_image.card_problems(pic(199, 630), "/a.png")[0]
    assert "Facebook" in share_image.card_problems(pic(630, 199), "/a.png", "summary_large_image")[0]
    assert share_image.card_problems(pic(1200, 630, "jpeg"), "/a.jpg") == []
    assert share_image.card_problems(pic(1200, 630, "jpeg"), "/a.JPEG") == []
    assert "rename it .png" in share_image.card_problems(pic(1200, 630), "/a.jpg")[0]
    assert share_image.card_problems(pic(1200, 630, "webp"), "/a") == []  # no name to disagree with


# ------------------------------------------------------------------ the live check

def test_live_check_reads_the_picture_bytes_it_was_sent(tmp_path):
    from tests.test_site_check import FakeWeb, live, make_site, problems
    fake = FakeWeb()
    root = make_site(tmp_path)
    result = live(fake, root)
    assert problems(result) == [], problems(result)
    assert any(c["name"] == "share-image" and "png 1200 x 630" in c["detail"] for c in result["checks"])
    status, headers, body = fake.routes["https://example.test/assets/og.png"]
    fake.routes["https://example.test/assets/og.png"] = (status, headers, body[: len(body) // 2])
    found = problems(live(fake, root))
    assert any("share-image" in p and "but the picture PNG is cut off" in p for p in found), found


def test_standard_library_only():
    tree = ast.parse((Path(share_image.__file__)).read_text())
    import sys
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] in sys.stdlib_module_names | {"__future__"}
