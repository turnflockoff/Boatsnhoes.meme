"""Share pictures read whole, the way a link-preview robot reads them (`share-image-v1`).

When someone pastes a link to the site into Facebook, X, Discord, Telegram or iMessage, a
robot fetches the page, reads `og:image` (X reads `twitter:image` first) and shows that
picture as the preview. Until 0.5.292 `site_check static` only read the first 24 bytes of
`og:image`, and only when it was a PNG, and never looked at `twitter:image` at all, so these
all passed (shown on a copy of the site with the real 0.5.291 checker, see BUILD-LOG):

  * `twitter:image` naming a file that isn't there, or a picture on another site over http;
  * `og:image` pointing at an SVG (`og-home.svg` sits right next to `og-home.png`; preview
    robots don't show SVG);
  * a PNG cut off half way (an interrupted upload) or with one damaged byte;
  * a JPEG saved under a `.png` name (Netlify sends it as `image/png`);
  * a tiny picture, or one over 5 MB;
  * `og:image:type` naming another kind of picture than the file is;
  * `apple-touch-icon` pointing at an SVG (iPhones and iPads want a PNG there).

`read()` reads a PNG, JPEG, GIF or WebP all the way through and returns its kind and size,
or raises `BadShareImage` with a plain reason. PNGs are checked hardest, because that is
what the site uses: every part's checksum, the header first, picture data present, the end
marker last, and the picture data unpacked to exactly the size the header promises (never
more than that is unpacked, so a "zip bomb" can't fill memory). JPEG, GIF and WebP are
checked for their header, size and end marker only.

Standard library only (the weekly live check on GitHub installs nothing).
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

RULE = "share-image-v1"

# The networks' published card limits (not re-fetched in this session; the lowest of them):
# X refuses card pictures of 5 MB or more; Facebook wants at least 200 x 200; X's large card
# (`summary_large_image`) wants at least 300 x 157.
MAX_BYTES = 5 * 1024 * 1024
MIN_SIDE = 200
LARGE_CARD_MIN = (300, 157)
APPLE_ICON_SIDE = 180  # what iOS asks for on current iPhones (a note only, not a failure)
MAX_SIDE = 8192  # anything bigger isn't a share picture; also bounds what is unpacked
MAX_PARTS = 10_000

MIME = {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
EXTENSIONS = {"png": (".png",), "jpeg": (".jpg", ".jpeg"), "gif": (".gif",), "webp": (".webp",)}

_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}  # colour type -> samples per pixel
_PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
_JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


class BadShareImage(ValueError):
    """The file isn't a picture a link-preview robot can show."""


@dataclass(frozen=True)
class ShareImage:
    kind: str  # "png", "jpeg", "gif" or "webp"
    width: int
    height: int
    size: int  # bytes

    @property
    def mime(self) -> str:
        return MIME[self.kind]


def kind_of(data: bytes) -> str | None:
    if data.startswith(_PNG_SIG):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _not_a_picture(data: bytes) -> str:
    head = data[:512].lstrip().lower()
    if head.startswith(b"<?xml") or b"<svg" in head:
        return "is an SVG drawing, not a PNG or JPEG picture"
    if head.startswith((b"<!doctype", b"<html")):
        return "is a web page, not a picture"
    if not data:
        return "is empty"
    return "isn't a PNG, JPEG, GIF or WebP picture"


def _size_ok(kind: str, width: int, height: int) -> None:
    if width <= 0 or height <= 0:
        raise BadShareImage(f"{kind.upper()} says it is {width} x {height} pixels")
    if width > MAX_SIDE or height > MAX_SIDE:
        raise BadShareImage(f"{kind.upper()} is {width} x {height} pixels, more than "
                            f"{MAX_SIDE} on a side")


def _png(data: bytes) -> tuple[int, int]:
    pos = len(_PNG_SIG)
    width = height = depth = colour = interlace = 0
    idat = []
    parts = 0
    ended = False
    while pos < len(data):
        parts += 1
        if parts > MAX_PARTS:
            raise BadShareImage("PNG has too many parts")
        if pos + 12 > len(data):
            raise BadShareImage("PNG is cut off (a part's header is missing)")
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        name = data[pos + 4:pos + 8]
        if length > 0x7FFFFFFF or pos + 12 + length > len(data):
            raise BadShareImage("PNG is cut off (a part runs past the end of the file)")
        if not all(65 <= c <= 90 or 97 <= c <= 122 for c in name):
            raise BadShareImage("PNG has a part with an invalid name (the file is damaged)")
        body = data[pos + 8:pos + 8 + length]
        crc = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])[0]
        label = name.decode("ascii")
        if zlib.crc32(name + body) & 0xFFFFFFFF != crc:
            raise BadShareImage(f"PNG part {label} is damaged (its checksum doesn't match)")
        pos += 12 + length
        if parts == 1:
            if name != b"IHDR" or length != 13:
                raise BadShareImage("PNG doesn't start with its header part (IHDR)")
            width, height, depth, colour, method, filt, interlace = struct.unpack(">IIBBBBB", body)
            _size_ok("png", width, height)
            if colour not in _PNG_DEPTHS or depth not in _PNG_DEPTHS[colour]:
                raise BadShareImage(f"PNG header names an impossible colour type {colour} "
                                    f"with bit depth {depth}")
            if method or filt or interlace not in (0, 1):
                raise BadShareImage("PNG header names an unknown compression, filter or "
                                    "interlace method")
        elif name == b"IHDR":
            raise BadShareImage("PNG has a second header part (IHDR)")
        elif name == b"IDAT":
            idat.append(body)
        elif name == b"IEND":
            ended = True
            break
        elif 65 <= name[0] <= 90 and name not in (b"PLTE",):
            # A capital first letter marks a part viewers must understand to show the picture.
            raise BadShareImage(f"PNG has a required part viewers don't know ({label})")
    if parts == 0:
        raise BadShareImage("PNG is cut off (nothing after the signature)")
    if not ended:
        raise BadShareImage("PNG is cut off (no end marker, IEND)")
    if not idat:
        raise BadShareImage("PNG has no picture data (IDAT)")
    if pos != len(data):
        raise BadShareImage(f"PNG has {len(data) - pos} bytes after its end marker")
    bits = depth * _PNG_CHANNELS[colour]
    if interlace == 0:
        expected = height * (1 + (width * bits + 7) // 8)
    else:  # Adam7: seven smaller pictures, each with its own filter bytes
        expected = 0
        for x0, y0, dx, dy in ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
                               (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)):
            w = (width - x0 + dx - 1) // dx if width > x0 else 0
            h = (height - y0 + dy - 1) // dy if height > y0 else 0
            if w and h:
                expected += h * (1 + (w * bits + 7) // 8)
    unpack = zlib.decompressobj()
    try:
        got = unpack.decompress(b"".join(idat), expected + 1)
    except zlib.error:
        raise BadShareImage("PNG picture data is damaged (it doesn't unpack)") from None
    if len(got) > expected:
        raise BadShareImage("PNG picture data is bigger than its header says")
    if not unpack.eof:
        raise BadShareImage("PNG picture data is cut off (it stops part way through)")
    if len(got) != expected:
        raise BadShareImage(f"PNG picture data is cut off ({len(got)} of {expected} bytes)")
    return width, height


def _jpeg(data: bytes) -> tuple[int, int]:
    pos = 2
    size = None
    parts = 0
    while pos + 4 <= len(data):
        parts += 1
        if parts > MAX_PARTS:
            raise BadShareImage("JPEG has too many parts")
        if data[pos] != 0xFF:
            raise BadShareImage("JPEG is damaged (a part doesn't start where it should)")
        marker = data[pos + 1]
        if marker == 0xFF:  # fill byte
            pos += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if marker == 0xD9:
            raise BadShareImage("JPEG ends before any picture data")
        length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if length < 2 or pos + 2 + length > len(data):
            raise BadShareImage("JPEG is cut off (a part runs past the end of the file)")
        if marker in _JPEG_SOF:
            if length < 8:
                raise BadShareImage("JPEG size part is too short")
            height, width = struct.unpack(">HH", data[pos + 5:pos + 9])
            size = (width, height)
        if marker == 0xDA:  # start of scan: the picture data follows
            break
        pos += 2 + length
    else:
        raise BadShareImage("JPEG is cut off (no picture data)")
    if size is None:
        raise BadShareImage("JPEG has no size part before its picture data")
    _size_ok("jpeg", *size)
    if not data.rstrip(b"\x00").endswith(b"\xff\xd9"):
        raise BadShareImage("JPEG is cut off (no end marker)")
    return size


def _gif(data: bytes) -> tuple[int, int]:
    if len(data) < 14:
        raise BadShareImage("GIF is cut off (no header)")
    width, height = struct.unpack("<HH", data[6:10])
    _size_ok("gif", width, height)
    if b"\x2c" not in data[13:]:
        raise BadShareImage("GIF has no picture in it")
    if not data.endswith(b"\x3b"):
        raise BadShareImage("GIF is cut off (no end marker)")
    return width, height


def _webp(data: bytes) -> tuple[int, int]:
    declared = struct.unpack("<I", data[4:8])[0] + 8 if len(data) >= 8 else -1
    if declared != len(data) and declared + 1 != len(data):  # RIFF pads to an even length
        raise BadShareImage(f"WebP is cut off or has extra bytes (it says {declared} bytes, "
                            f"the file is {len(data)})")
    chunk, body = data[12:16], data[20:]
    if chunk == b"VP8 " and len(body) >= 10 and body[3:6] == b"\x9d\x01\x2a":
        w, h = struct.unpack("<HH", body[6:10])
        size = (w & 0x3FFF, h & 0x3FFF)
    elif chunk == b"VP8L" and len(body) >= 5 and body[0] == 0x2F:
        bits = int.from_bytes(body[1:5], "little")
        size = ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
    elif chunk == b"VP8X" and len(body) >= 10:
        size = (int.from_bytes(body[4:7], "little") + 1, int.from_bytes(body[7:10], "little") + 1)
    else:
        raise BadShareImage("WebP has no picture part it can be read by")
    _size_ok("webp", *size)
    return size


def read_bytes(data: bytes) -> ShareImage:
    if len(data) > MAX_BYTES:
        raise BadShareImage(f"is {len(data):,} bytes; X won't show a card picture of 5 MB or "
                            "more (keep it well under, about 1 MB is plenty)")
    kind = kind_of(data)
    if kind is None:
        raise BadShareImage(_not_a_picture(data))
    width, height = {"png": _png, "jpeg": _jpeg, "gif": _gif, "webp": _webp}[kind](data)
    return ShareImage(kind, width, height, len(data))


def read(path: Path) -> ShareImage:
    """Read a picture file all the way through (never more than MAX_BYTES + 1 bytes)."""
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_BYTES + 1)
    except OSError as exc:
        raise BadShareImage(f"can't be read ({exc.strerror or exc})") from None
    if len(data) > MAX_BYTES:
        try:
            whole = path.stat().st_size
        except OSError:
            whole = len(data)
        raise BadShareImage(f"is {whole:,} bytes; X won't show a card picture of 5 MB or more "
                            "(keep it well under, about 1 MB is plenty)")
    return read_bytes(data)


def card_problems(image: ShareImage, path: str, card: str = "") -> list[str]:
    """What a share card picture breaks, beyond being readable: too small, wrong file name."""
    problems = []
    if image.width < MIN_SIDE or image.height < MIN_SIDE:
        problems.append(f"is {image.width} x {image.height} pixels; Facebook wants at least "
                        f"{MIN_SIDE} x {MIN_SIDE} (1200 x 630 is the usual size)")
    elif card.strip().lower() == "summary_large_image" and (
            image.width < LARGE_CARD_MIN[0] or image.height < LARGE_CARD_MIN[1]):
        problems.append(f"is {image.width} x {image.height} pixels; X's large card wants at least "
                        f"{LARGE_CARD_MIN[0]} x {LARGE_CARD_MIN[1]}")
    problems += name_problems(image, path)
    return problems


def name_problems(image: ShareImage, path: str) -> list[str]:
    """A file whose name says another kind than its bytes: Netlify sends the type by name."""
    suffix = Path(path).suffix.lower()
    if suffix and suffix not in EXTENSIONS[image.kind]:
        return [f"is a {image.kind.upper()} saved under a {suffix} name; the site sends it as "
                f"{_mime_of_suffix(suffix)}, so some previews refuse it (rename it "
                f"{EXTENSIONS[image.kind][0]})"]
    return []


def _mime_of_suffix(suffix: str) -> str:
    for kind, names in EXTENSIONS.items():
        if suffix in names:
            return MIME[kind]
    return f"whatever {suffix} means to Netlify"

