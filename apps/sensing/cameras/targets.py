"""Procedural test cards. No images, recordings or fonts to install."""

from math import cos, pi, sin, sqrt

from PIL import Image, ImageDraw, ImageFilter


def background(top: str, bottom: str) -> Image.Image:
    return Image.composite(
        Image.new("RGB", (960, 540), bottom),
        Image.new("RGB", (960, 540), top),
        Image.linear_gradient("L").resize((960, 540)),
    )


def chart() -> Image.Image:
    image = background("#314463", "#121d31")
    d = ImageDraw.Draw(image)
    for x in range(0, 961, 40):
        d.line((x, 0, x, 540), "#384961")
    for y in range(10, 541, 40):
        d.line((0, y, 960, y), "#384961")
    d.rounded_rectangle((172, 70, 798, 480), 16, "#101927")
    d.rounded_rectangle((167, 61, 793, 471), 16, "#1c2026", "#83909e", 2)
    colors = [
        "974f39",
        "f3ae85",
        "6c9bea",
        "37947b",
        "9071c4",
        "65d5ce",
        "ff853d",
        "415eca",
        "ed485b",
        "664194",
        "9bdd51",
        "ffb530",
        "2743a6",
        "21ad63",
        "e83338",
        "ffe046",
        "c54d9e",
        "0598cd",
        "fcfbf3",
        "cfd1ce",
        "a4abaa",
        "828587",
        "53575a",
        "23262c",
    ]
    for i, color in enumerate(colors):
        x, y = 188 + i % 6 * 99, 80 + i // 6 * 94
        d.rounded_rectangle((x, y, x + 90, y + 84), 3, "#" + color)
    for x in (136, 824):
        for y in (92, 440):
            d.line((x - 12, y, x + 12, y), "white", 2)
            d.line((x, y - 12, x, y + 12), "white", 2)
    return image


def resolution() -> Image.Image:
    image = background("#e8e4d9", "#b5b7b4")
    d = ImageDraw.Draw(image)
    ink = "#172331"
    for i in range(48):
        d.pieslice((279, 65, 681, 467), i * 7.5, i * 7.5 + 3.75, ink)
    d.ellipse((461, 247, 499, 285), "#f1ad38", ink, 3)
    for x in (165, 795):
        for i in range(6):
            y = 89 + i * 62
            step = 3 + i * 2
            for a in range(-57, 58 - step, step * 2):
                d.rectangle((x + a, y, x + a + step - 1, y + 44), ink)
        for y in (60, 473):
            d.polygon([(x - 8, y), (x + 8, y), (x, y + 9)], ink)
    for i in range(20):
        for j in range(2):
            for offset in [20, 900]:
                d.rectangle(
                    (offset + j * 20, 70 + 20 * i, offset + j * 20 + 19, 89 + 20 * i),
                    ink if (i + j) % 2 else "white",
                )
    return image


def still_life() -> Image.Image:
    image = background("#206a73", "#b3e2d9")
    d = ImageDraw.Draw(image)
    d.rectangle((0, 300, 960, 540), "#abcfc8")
    for y in (300, 313, 331, 355, 388, 434, 499):
        d.line((0, y, 960, y), "#85b4b0", 2)
    for x in range(-700, 1700, 95):
        d.line((480 + (x - 480) * 0.36, 300, x, 540), "#85b4b0", 2)
    shadows = Image.new("L", image.size)
    pen = ImageDraw.Draw(shadows)
    for box in [(163, 309, 480, 372), (350, 313, 796, 412), (576, 390, 906, 461)]:
        pen.ellipse(box, 145)
    image.paste(
        "#173d46", (0, 0, 960, 540), shadows.filter(ImageFilter.GaussianBlur(16))
    )
    d = ImageDraw.Draw(image)
    for y in range(210, 0, -1):
        d.ellipse((155, 76 + y, 357, 147 + y), "#202e4c")
    for i in range(202):
        v = 0.48 + 0.52 * cos((i - 35) * pi / 175)
        offset = 35 * sqrt(1 - ((i - 101) / 101) ** 2)
        d.line(
            (155 + i, 112, 155 + i, 322 + offset),
            (int(24 + 48 * v), int(41 + 94 * v), int(95 + 155 * v)),
        )
    d.ellipse((155, 76, 357, 147), "#8abafe")
    d.polygon([(369, 177), (543, 131), (670, 181), (501, 237)], "#ff9270")
    d.polygon([(369, 177), (501, 237), (501, 439), (369, 364)], "#fc5635")
    d.polygon([(501, 237), (670, 181), (670, 374), (501, 439)], "#b82822")
    for i in range(8):
        x, y = 522 + 15 * i, 273 - 5 * i
        d.polygon([(x, y), (x + 7, y - 2), (x + 7, y + 65), (x, y + 67)], "#fff5e2")
    for y in range(-105, 106):
        for x in range(-105, 106):
            z = 105**2 - x * x - y * y
            if z < 0:
                continue
            light = max(0, (-0.55 * x - 0.62 * y + 0.55 * sqrt(z)) / 105)
            image.putpixel(
                (702 + x, 345 + y),
                (
                    int(196 + 59 * min(1, light * 3)),
                    int(101 + 134 * light),
                    int(12 + 95 * light**2),
                ),
            )
    return image


def target(key: str) -> Image.Image:
    if key == "e331":
        return chart()
    if key == "c120":
        return resolution()
    image = still_life()
    if key == "tele":
        image = image.crop((365, 180, 845, 450)).resize(
            (960, 540), Image.Resampling.LANCZOS
        )
    return image


def animate(base: Image.Image, t: float) -> Image.Image:
    image = base.copy()
    d = ImageDraw.Draw(image)
    for i in range(41):
        x = 240 + i * 12
        d.line((x, 501, x, 509 if i % 5 else 516), "#141e2e", 3)
        d.line((x + 1, 501, x + 1, 509 if i % 5 else 516), "#fafafa")
    x = 480 + int(234 * sin(t * 1.6))
    d.polygon([(x - 9, 483), (x + 9, 483), (x, 498)], "#ffb139", "#242930")
    return image
