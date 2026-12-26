"""CSS colours, the colour part of CSS filters, and WCAG contrast. Standard library only.

Used by `disclaimer_check` (0.5.242, `disclaimer-v5`) to work out what colour a visitor really
sees the approved disclaimer in, and what it sits on. `site_check` runs on GitHub with no
packages installed, so this module imports nothing outside Python itself.

A colour here is `(r, g, b, a)`: red, green and blue from 0 to 255 (floats, so filters don't
round as they go) and alpha from 0 to 1.

`parse` reads: the 148 named colours, `transparent`, `#rgb`/`#rgba`/`#rrggbb`/`#rrggbbaa`,
`rgb()`/`rgba()`, `hsl()`/`hsla()` (old comma form and new space/slash form, `none` as 0),
`hwb()`, and `color-mix(in srgb | srgb-linear, ...)`. It returns None for anything else
(`lab()`, `oklch()`, `color(display-p3 ...)`, `light-dark()`, system colours, a `color-mix()`
in another space, or something the browser would throw away): the caller decides what "can't
read" means. `currentcolor` is filled in from the `current` argument.

`apply_filter` runs the CSS filter functions that change colour (`brightness`, `contrast`,
`grayscale`, `hue-rotate`, `invert`, `opacity`, `saturate`, `sepia`) with the matrices from the
Filter Effects spec, in sRGB, the way Chromium draws them.
"""
from __future__ import annotations

import math
import re

Color = tuple  # (r, g, b, a)

_NAMED_HEX = (
    "aliceblue f0f8ff antiquewhite faebd7 aqua 00ffff aquamarine 7fffd4 azure f0ffff beige f5f5dc "
    "bisque ffe4c4 black 000000 blanchedalmond ffebcd blue 0000ff blueviolet 8a2be2 brown a52a2a "
    "burlywood deb887 cadetblue 5f9ea0 chartreuse 7fff00 chocolate d2691e coral ff7f50 "
    "cornflowerblue 6495ed cornsilk fff8dc crimson dc143c cyan 00ffff darkblue 00008b "
    "darkcyan 008b8b darkgoldenrod b8860b darkgray a9a9a9 darkgreen 006400 darkgrey a9a9a9 "
    "darkkhaki bdb76b darkmagenta 8b008b darkolivegreen 556b2f darkorange ff8c00 "
    "darkorchid 9932cc darkred 8b0000 darksalmon e9967a darkseagreen 8fbc8f darkslateblue 483d8b "
    "darkslategray 2f4f4f darkslategrey 2f4f4f darkturquoise 00ced1 darkviolet 9400d3 "
    "deeppink ff1493 deepskyblue 00bfff dimgray 696969 dimgrey 696969 dodgerblue 1e90ff "
    "firebrick b22222 floralwhite fffaf0 forestgreen 228b22 fuchsia ff00ff gainsboro dcdcdc "
    "ghostwhite f8f8ff gold ffd700 goldenrod daa520 gray 808080 green 008000 greenyellow adff2f "
    "grey 808080 honeydew f0fff0 hotpink ff69b4 indianred cd5c5c indigo 4b0082 ivory fffff0 "
    "khaki f0e68c lavender e6e6fa lavenderblush fff0f5 lawngreen 7cfc00 lemonchiffon fffacd "
    "lightblue add8e6 lightcoral f08080 lightcyan e0ffff lightgoldenrodyellow fafad2 "
    "lightgray d3d3d3 lightgreen 90ee90 lightgrey d3d3d3 lightpink ffb6c1 lightsalmon ffa07a "
    "lightseagreen 20b2aa lightskyblue 87cefa lightslategray 778899 lightslategrey 778899 "
    "lightsteelblue b0c4de lightyellow ffffe0 lime 00ff00 limegreen 32cd32 linen faf0e6 "
    "magenta ff00ff maroon 800000 mediumaquamarine 66cdaa mediumblue 0000cd mediumorchid ba55d3 "
    "mediumpurple 9370db mediumseagreen 3cb371 mediumslateblue 7b68ee mediumspringgreen 00fa9a "
    "mediumturquoise 48d1cc mediumvioletred c71585 midnightblue 191970 mintcream f5fffa "
    "mistyrose ffe4e1 moccasin ffe4b5 navajowhite ffdead navy 000080 oldlace fdf5e6 olive 808000 "
    "olivedrab 6b8e23 orange ffa500 orangered ff4500 orchid da70d6 palegoldenrod eee8aa "
    "palegreen 98fb98 paleturquoise afeeee palevioletred db7093 papayawhip ffefd5 "
    "peachpuff ffdab9 peru cd853f pink ffc0cb plum dda0dd powderblue b0e0e6 purple 800080 "
    "rebeccapurple 663399 red ff0000 rosybrown bc8f8f royalblue 4169e1 saddlebrown 8b4513 "
    "salmon fa8072 sandybrown f4a460 seagreen 2e8b57 seashell fff5ee sienna a0522d silver c0c0c0 "
    "skyblue 87ceeb slateblue 6a5acd slategray 708090 slategrey 708090 snow fffafa "
    "springgreen 00ff7f steelblue 4682b4 tan d2b48c teal 008080 thistle d8bfd8 tomato ff6347 "
    "turquoise 40e0d0 violet ee82ee wheat f5deb3 white ffffff whitesmoke f5f5f5 yellow ffff00 "
    "yellowgreen 9acd32"
)
_words = _NAMED_HEX.split()
NAMED: dict[str, tuple[int, int, int]] = {
    _words[i]: (int(_words[i + 1][0:2], 16), int(_words[i + 1][2:4], 16), int(_words[i + 1][4:6], 16))
    for i in range(0, len(_words), 2)
}
del _words

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?"


def _clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def _split_args(inner: str) -> tuple[list[str], str | None, bool] | None:
    """(channel arguments, alpha or None, legacy comma form) or None if malformed."""
    inner = inner.strip()
    if "," in inner:
        parts = [p.strip() for p in inner.split(",")]
        if "/" in inner or any(not p for p in parts):
            return None
        if len(parts) == 4:
            return parts[:3], parts[3], True
        return (parts, None, True) if len(parts) == 3 else None
    alpha = None
    if "/" in inner:
        inner, alpha = inner.split("/", 1)
        alpha = alpha.strip()
        if not alpha or "/" in alpha:
            return None
    parts = inner.split()
    return (parts, alpha, False) if len(parts) == 3 else None


def _number(text: str, percent_scale: float | None) -> float | None:
    """A plain number, or a percentage times percent_scale/100 (None: % not allowed)."""
    t = text.strip().lower()
    if t == "none":
        return 0.0
    if t.endswith("%"):
        if percent_scale is None or not re.fullmatch(_NUM, t[:-1]):
            return None
        return float(t[:-1]) * percent_scale / 100
    return float(t) if re.fullmatch(_NUM, t) else None


def _alpha(text: str | None) -> float | None:
    if text is None:
        return 1.0
    a = _number(text, 1.0)
    return None if a is None else _clamp(a, 0.0, 1.0)


def _hue(text: str) -> float | None:
    t = text.strip().lower()
    if t == "none":
        return 0.0
    m = re.fullmatch(rf"({_NUM})(deg|grad|rad|turn)?", t)
    if not m:
        return None
    n = float(m.group(1))
    return {None: n, "deg": n, "grad": n * 0.9, "rad": math.degrees(n), "turn": n * 360}[m.group(2)] % 360


def _hsl_to_rgb(h: float, s: float, l: float) -> tuple[float, float, float]:
    s, l = _clamp(s, 0, 100) / 100, _clamp(l, 0, 100) / 100

    def f(n: float) -> float:
        k = (n + h / 30) % 12
        a = s * min(l, 1 - l)
        return 255 * (l - a * max(-1.0, min(k - 3, 9 - k, 1.0)))
    return f(0), f(8), f(4)


def _hwb_to_rgb(h: float, w: float, b: float) -> tuple[float, float, float]:
    w, b = _clamp(w, 0, 100) / 100, _clamp(b, 0, 100) / 100
    if w + b >= 1:
        g = 255 * w / (w + b)
        return g, g, g
    r, gg, bb = _hsl_to_rgb(h, 100, 50)
    return tuple(c * (1 - w - b) + 255 * w for c in (r, gg, bb))


def _func_body(v: str, name: str) -> str | None:
    if not (v.startswith(name + "(") and v.endswith(")")):
        return None
    inner = v[len(name) + 1:-1]
    depth = 0
    for ch in inner:
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if depth < 0:
            return None
    return inner if depth == 0 else None


def _top_split(text: str, sep: str) -> list[str]:
    out, depth, cur = [], 0, []
    for ch in text:
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _to_linear(c: float) -> float:
    c = c / 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _from_linear(c: float) -> float:
    c = _clamp(c, 0.0, 1.0)
    return 255 * (c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055)


def _mix(inner: str, current: Color | None) -> Color | None:
    parts = [p.strip() for p in _top_split(inner, ",")]
    if len(parts) != 3:
        return None
    space = parts[0].split()
    if len(space) != 2 or space[0] != "in" or space[1] not in ("srgb", "srgb-linear"):
        return None
    colors, shares = [], []
    for part in parts[1:]:
        tokens = _top_split(part, " ")
        tokens = [t for t in tokens if t.strip()]
        pct = [t for t in tokens if t.strip().endswith("%") and re.fullmatch(_NUM, t.strip()[:-1])]
        rest = " ".join(t for t in tokens if t not in pct)
        if len(pct) > 1 or not rest:
            return None
        c = parse(rest, current)
        if c is None:
            return None
        share = float(pct[0].strip()[:-1]) if pct else None
        if share is not None and not 0 <= share <= 100:
            return None  # the browser throws the declaration away
        colors.append(c)
        shares.append(share)
    p1, p2 = shares
    if p1 is None and p2 is None:
        p1 = p2 = 50.0
    elif p1 is None:
        p1 = 100 - p2
    elif p2 is None:
        p2 = 100 - p1
    total = p1 + p2
    if total <= 0:
        return None
    scale = min(total, 100) / 100  # a sum under 100% makes the result see-through
    w1, w2 = p1 / total, p2 / total
    (c1, c2) = colors
    a = c1[3] * w1 + c2[3] * w2
    if a <= 0:
        return (0.0, 0.0, 0.0, 0.0)
    if space[1] == "srgb":
        rgb = [(c1[i] * c1[3] * w1 + c2[i] * c2[3] * w2) / a for i in range(3)]
    else:
        lin = [(_to_linear(c1[i]) * c1[3] * w1 + _to_linear(c2[i]) * c2[3] * w2) / a for i in range(3)]
        rgb = [_from_linear(x) for x in lin]
    return (*rgb, a * scale)


def parse(value: str, current: Color | None = None) -> Color | None:
    """The colour `value` names, or None when this module can't read it."""
    v = value.strip().lower()
    if not v:
        return None
    if v == "currentcolor":
        return current
    if v == "transparent":
        return (0.0, 0.0, 0.0, 0.0)
    if v in NAMED:
        return (*map(float, NAMED[v]), 1.0)
    m = re.fullmatch(r"#([0-9a-f]+)", v)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(ch * 2 for ch in h)
        if len(h) not in (6, 8):
            return None
        return (float(int(h[0:2], 16)), float(int(h[2:4], 16)), float(int(h[4:6], 16)),
                int(h[6:8], 16) / 255 if len(h) == 8 else 1.0)
    inner = _func_body(v, "color-mix")
    if inner is not None:
        return _mix(inner, current)
    for name in ("rgba", "rgb", "hsla", "hsl", "hwb"):
        inner = _func_body(v, name)
        if inner is None:
            continue
        split = _split_args(inner)
        if split is None:
            return None
        args, alpha_text, legacy = split
        if legacy and name == "hwb":
            return None
        a = _alpha(alpha_text)
        if a is None:
            return None
        if name.startswith("rgb"):
            chans = [_number(x, 255.0) for x in args]
            if any(c is None for c in chans):
                return None
            if legacy and len({x.strip().endswith("%") for x in args}) > 1:
                return None  # the old comma form can't mix numbers and percentages
            return (*(_clamp(c, 0, 255) for c in chans), a)
        h = _hue(args[0])
        x, y = (_number(t, 100.0) for t in args[1:])
        if h is None or x is None or y is None:
            return None
        if legacy and not all(t.strip().endswith("%") for t in args[1:]):
            return None
        rgb = _hsl_to_rgb(h, x, y) if name.startswith("hsl") else _hwb_to_rgb(h, x, y)
        return (*rgb, a)
    return None


# ------------------------------------------------------------------ filters

def _matrix(c: Color, m: list[float]) -> Color:
    r, g, b = c[0] / 255, c[1] / 255, c[2] / 255
    out = [m[i * 3] * r + m[i * 3 + 1] * g + m[i * 3 + 2] * b for i in range(3)]
    return (*(255 * _clamp(x, 0.0, 1.0) for x in out), c[3])


def apply_filter(c: Color, ops: list[tuple[str, float]]) -> Color:
    """c after the colour-changing filter functions in ops, in order. `blur` and `drop-shadow`
    don't change the text's colour and are skipped here."""
    for name, x in ops:
        if name == "brightness":
            c = (*(_clamp(ch * x, 0, 255) for ch in c[:3]), c[3])
        elif name == "contrast":
            c = (*(_clamp((ch / 255 - 0.5) * x + 0.5, 0, 1) * 255 for ch in c[:3]), c[3])
        elif name == "invert":
            c = (*((x + (ch / 255) * (1 - 2 * x)) * 255 for ch in c[:3]), c[3])
        elif name == "opacity":
            c = (*c[:3], c[3] * x)
        elif name == "grayscale":
            k = 1 - x
            c = _matrix(c, [0.2126 + 0.7874 * k, 0.7152 - 0.7152 * k, 0.0722 - 0.0722 * k,
                            0.2126 - 0.2126 * k, 0.7152 + 0.2848 * k, 0.0722 - 0.0722 * k,
                            0.2126 - 0.2126 * k, 0.7152 - 0.7152 * k, 0.0722 + 0.9278 * k])
        elif name == "sepia":
            k = 1 - x
            c = _matrix(c, [0.393 + 0.607 * k, 0.769 - 0.769 * k, 0.189 - 0.189 * k,
                            0.349 - 0.349 * k, 0.686 + 0.314 * k, 0.168 - 0.168 * k,
                            0.272 - 0.272 * k, 0.534 - 0.534 * k, 0.131 + 0.869 * k])
        elif name == "saturate":
            s = x
            c = _matrix(c, [0.213 + 0.787 * s, 0.715 - 0.715 * s, 0.072 - 0.072 * s,
                            0.213 - 0.213 * s, 0.715 + 0.285 * s, 0.072 - 0.072 * s,
                            0.213 - 0.213 * s, 0.715 - 0.715 * s, 0.072 + 0.928 * s])
        elif name == "hue-rotate":
            a = math.radians(x)
            co, si = math.cos(a), math.sin(a)
            c = _matrix(c, [0.213 + co * 0.787 - si * 0.213, 0.715 - co * 0.715 - si * 0.715,
                            0.072 - co * 0.072 + si * 0.928,
                            0.213 - co * 0.213 + si * 0.143, 0.715 + co * 0.285 + si * 0.140,
                            0.072 - co * 0.072 - si * 0.283,
                            0.213 - co * 0.213 - si * 0.787, 0.715 - co * 0.715 + si * 0.715,
                            0.072 + co * 0.928 + si * 0.072])
    return c


# ------------------------------------------------------------------ contrast

def over(fg: Color, bg: Color) -> Color:
    """fg painted over bg (bg's alpha kept as is: callers pass an opaque bg)."""
    a = fg[3]
    return (*(fg[i] * a + bg[i] * (1 - a) for i in range(3)), bg[3])


def luminance(c: Color) -> float:
    r, g, b = (_to_linear(_clamp(ch, 0, 255)) for ch in c[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: Color, b: Color) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def hex_of(c: Color) -> str:
    return "#" + "".join(f"{int(round(_clamp(ch, 0, 255))):02x}" for ch in c[:3])
