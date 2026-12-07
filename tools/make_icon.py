# -*- coding: utf-8 -*-
"""Рисует иконку программы и собирает docs/icon.ico (без сторонних библиотек).

Смысл картинки: широкий экран 16:9, в центре которого стоит вертикальный
ролик, а по бокам — фон, которым программа закрывает пустые места.

    python tools/make_icon.py
"""
import os
import struct
import zlib

SIZES = [16, 24, 32, 48, 64, 128, 256]
SS = 3  # сглаживание: рисуем крупнее и усредняем

NAVY_TOP = (22, 58, 102)
NAVY_BOTTOM = (7, 20, 40)
SCREEN_SIDE = (30, 86, 150)
VIDEO = (238, 243, 250)
PLAY = (14, 42, 79)


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def rounded(x, y, x0, y0, x1, y1, r):
    """Точка внутри прямоугольника со скруглёнными углами?"""
    if x < x0 or x > x1 or y < y0 or y > y1:
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    dx, dy = x - cx, y - cy
    return dx * dx + dy * dy <= r * r


def render(size):
    S = size * SS
    px = bytearray(S * S * 4)

    # внешняя плитка
    pad = S * 0.02
    ox0, oy0, ox1, oy1 = pad, pad, S - pad, S - pad
    orad = S * 0.20

    # экран 16:9 по центру
    sw = S * 0.76
    sh = sw * 9.0 / 16.0
    sx0 = (S - sw) / 2.0
    sy0 = (S - sh) / 2.0
    sx1, sy1 = sx0 + sw, sy0 + sh
    srad = max(1.0, S * 0.03)

    # вертикальный ролик внутри экрана
    vw = sh * 9.0 / 16.0
    vx0 = (S - vw) / 2.0
    vx1 = vx0 + vw

    # треугольник «плей» в центре ролика
    tri_h = sh * 0.42
    tri_w = tri_h * 0.86
    tx0 = (S - tri_w) / 2.0 + tri_w * 0.08
    tcy = S / 2.0

    for y in range(S):
        yy = y + 0.5
        row = y * S * 4
        for x in range(S):
            xx = x + 0.5
            i = row + x * 4
            if not rounded(xx, yy, ox0, oy0, ox1, oy1, orad):
                continue  # прозрачный угол
            c = lerp(NAVY_TOP, NAVY_BOTTOM, (yy - oy0) / (oy1 - oy0))
            if rounded(xx, yy, sx0, sy0, sx1, sy1, srad):
                if vx0 <= xx <= vx1:
                    c = VIDEO
                    # треугольник
                    t = (yy - (tcy - tri_h / 2.0)) / tri_h
                    if 0.0 <= t <= 1.0:
                        half = abs(t - 0.5) * 2.0
                        if tx0 <= xx <= tx0 + tri_w * (1.0 - half):
                            c = PLAY
                else:
                    # боковой фон — чуть темнее к краям экрана
                    d = min(abs(xx - sx0), abs(xx - sx1)) / max(1.0, (vx0 - sx0))
                    c = lerp(lerp(SCREEN_SIDE, NAVY_BOTTOM, 0.45), SCREEN_SIDE,
                             min(1.0, d))
            px[i] = c[0]
            px[i + 1] = c[1]
            px[i + 2] = c[2]
            px[i + 3] = 255

    # усреднение до нужного размера
    out = bytearray(size * size * 4)
    n = SS * SS
    for y in range(size):
        for x in range(size):
            r = g = b = a = 0
            for dy in range(SS):
                base = ((y * SS + dy) * S + x * SS) * 4
                for dx in range(SS):
                    i = base + dx * 4
                    al = px[i + 3]
                    r += px[i] * al
                    g += px[i + 1] * al
                    b += px[i + 2] * al
                    a += al
            o = (y * size + x) * 4
            if a:
                out[o] = r // a
                out[o + 1] = g // a
                out[o + 2] = b // a
            out[o + 3] = a // n
    return bytes(out)


def png(size, rgba):
    def chunk(tag, data):
        c = tag + data
        return (struct.pack(">I", len(data)) + c
                + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF))
    raw = bytearray()
    stride = size * 4
    for y in range(size):
        raw.append(0)
        raw += rgba[y * stride:(y + 1) * stride]
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    docs = os.path.join(os.path.dirname(here), "docs")
    if not os.path.isdir(docs):
        os.makedirs(docs)
    images = []
    for s in SIZES:
        data = png(s, render(s))
        images.append((s, data))
        print("  %dx%d — %d байт" % (s, s, len(data)))
    with open(os.path.join(docs, "icon_256.png"), "wb") as f:
        f.write(images[-1][1])
    # сборка .ico (PNG внутри контейнера, Windows Vista и новее)
    n = len(images)
    offset = 6 + 16 * n
    head = struct.pack("<HHH", 0, 1, n)
    entries, blobs = b"", b""
    for s, data in images:
        b = 0 if s == 256 else s
        entries += struct.pack("<BBBBHHII", b, b, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    out = os.path.join(docs, "icon.ico")
    with open(out, "wb") as f:
        f.write(head + entries + blobs)
    print("готово:", out, os.path.getsize(out), "байт")


if __name__ == "__main__":
    main()
