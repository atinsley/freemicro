"""Draw FreeMicro's app icon (a pad with lit keys) and build ``FreeMicro.icns``.

Pure Python (zlib PNG writer) plus macOS ``sips`` and ``iconutil`` - no image
libraries. Run: ``python packaging/make_icon.py``.
"""

import math
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

SIZE = 1024
HERE = Path(__file__).resolve().parent

KEY_COLOURS = [
    (0x30, 0x4F, 0xFE), (0xFF, 0xC4, 0x00), (0x00, 0xFF, 0x4C),
    (0xFF, 0xFF, 0xFF), (0x30, 0x4F, 0xFE), (0xFF, 0x00, 0x33),
]


def rounded_rect_alpha(x, y, x0, y0, x1, y1, r):
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    d = math.hypot(x - cx, y - cy) - r
    return max(0.0, min(1.0, 0.5 - d))


def blend(dst, src, a):
    return tuple(int(d + (s - d) * a) for d, s in zip(dst, src))


def draw():
    rows = []
    margin, body_r = 100, 180
    keys = []
    pad = 200
    cell = (SIZE - 2 * pad) / 3
    for i in range(6):
        col, row = i % 3, i // 3
        kx0 = pad + col * cell + 22
        ky0 = 330 + row * (cell * 0.9) + 22
        keys.append((kx0, ky0, kx0 + cell - 44, ky0 + cell * 0.9 - 44, KEY_COLOURS[i]))
    for y in range(SIZE):
        row = bytearray([0])
        for x in range(SIZE):
            a = rounded_rect_alpha(x, y, margin, margin, SIZE - margin, SIZE - margin, body_r)
            if a <= 0:
                row += b"\0\0\0\0"
                continue
            shade = 34 + int(18 * (1 - y / SIZE))
            colour = (shade, shade, shade + 4)
            # the dial
            dist = math.hypot(x - 300, y - 240)
            if dist < 70:
                colour = blend(colour, (90, 90, 96), max(0.0, min(1.0, 70 - dist)))
            for kx0, ky0, kx1, ky1, kc in keys:
                ka = rounded_rect_alpha(x, y, kx0, ky0, kx1, ky1, 40)
                if ka > 0:
                    colour = blend(colour, blend((235, 235, 235), kc, 0.75), ka)
            row += bytes(colour) + bytes([int(255 * a)])
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def main():
    out = HERE / "icons"
    out.mkdir(exist_ok=True)
    master = out / "freemicro.png"
    master.write_bytes(draw())
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "FreeMicro.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                px = size * scale
                name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
                subprocess.run(
                    ["sips", "-z", str(px), str(px), str(master), "--out", str(iconset / name)],
                    check=True, capture_output=True,
                )
        subprocess.run(
            ["iconutil", "-c", "icns", str(iconset), "-o", str(out / "freemicro.icns")],
            check=True,
        )
    print(out / "freemicro.icns")


if __name__ == "__main__":
    main()
