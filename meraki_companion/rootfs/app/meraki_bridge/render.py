"""Portable PNG export. Missing optional Pillow never discards a shot."""

from io import BytesIO

from .flow import saved_cup_flow


def render_png(shot):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1200, 548), "#eef3ef")
    draw = ImageDraw.Draw(image)
    ink, muted = "#192b24", "#4f6258"

    def text(x, y, value, size=18, color=ink):
        draw.text((x, y), value, font=ImageFont.load_default(size=size), fill=color)

    text(28, 24, "Meraki Shot Graph - Home Assistant", 36)
    last = shot["samples"][-1]
    for x, title, value in [
        (28, "Brew time", f"{last[0] if shot.get('stop_elapsed') is None else shot['stop_elapsed']:.1f} s"),
        (
            606,
            "Cup weight",
            f"{last[1] if shot.get('settled_yield') is None else shot['settled_yield']:.1f} g",
        ),
    ]:
        draw.rounded_rectangle((x, 95, x + 566, 170), radius=12, fill="#e0e9e2")
        text(x + 15, 104, title, 16, muted)
        text(x + 15, 130, value, 27)
    duration = max(1, last[0])
    weights = [row[1] for row in shot["samples"]]
    flows = saved_cup_flow(shot["samples"])
    for x, title, values, unit, color in [
        (28, "Cup weight", weights, "g", "#b87333"),
        (606, "Cup flow", flows, "g/s", "#206951"),
    ]:
        draw.rounded_rectangle((x, 185, x + 566, 515), radius=12, fill="white")
        text(x + 16, 198, title, 22)
        valid = [value for value in values if value is not None]
        high = max(2 if unit == "g/s" else 40, max(valid, default=0) * 1.05)
        low = min(0, min(valid, default=0))
        left, right, top, bottom = x + 82, x + 538, 245, 468

        def point(t, value):
            return left + (right - left) * t / duration, bottom - (bottom - top) * (value - low) / (
                high - low
            )

        for tick in range(3):
            value = low + (high - low) * tick / 2
            y = point(0, value)[1]
            draw.line((left, y, right, y), fill="#c7d3cc")
            text(x + 9, y - 8, f"{value:.1f} {unit}", 14, muted)
        for tick in range(4):
            t = duration * tick / 3
            text(point(t, 0)[0] - 12, 484, f"{t:.0f} s", 14, muted)
        previous = None
        for index, row in enumerate(shot["samples"]):
            value = values[index]
            if value is None:
                previous = None
                continue
            current = point(row[0], value)
            if previous and 0 < row[0] - previous[0] <= 0.85:
                draw.line((*previous[1], *current), fill=color, width=2)
            previous = row[0], current
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
