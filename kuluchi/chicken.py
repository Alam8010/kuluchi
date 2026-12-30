"""Draws Kuluchi: a small round chicken, yellow and on its feet when awake, blue and lying down when asleep.

Everything about a picture follows from its `Pose`. The window moves the pose a
little closer to where it should be with every frame, so nothing ever jumps:
waking up is just "stands" going from 0 to 1 while the blue turns into yellow.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFont

Point = tuple[float, float]

YELLOW, BLUE, GREY = (255, 208, 58), (92, 148, 226), (128, 140, 160)
BEAK, COMB = (255, 140, 40), (240, 84, 70)
INK = (44, 34, 38)
SHARPER, LARGEST = 2, 1100  # drawn this many times larger (up to so many pixels), and then made smaller: that gives smooth edges


@dataclass
class Pose:
    """All from 0 to 1, unless it says otherwise."""

    colour: tuple[float, float, float] = BLUE
    stands: float = 0.0
    eyes: float = 0.0  # how far open
    beak: float = 0.0  # how far open
    wings: float = 0.0  # how far lifted
    look: float = 0.0  # -1 looks left, 1 right
    up: float = 0.0  # looks up, as when thinking
    lean: float = 0.0  # the whole body, in degrees
    hop: float = 0.0  # off the ground
    breath: float = 0.0  # -1 to 1
    worry: float = 0.0
    glow: float = 0.0  # the light around it
    snore: float = 0.0  # how clearly the z's can be seen


class Chicken:
    def __init__(self, background: tuple[int, int, int]) -> None:
        self._background = background
        self._size = self._big = 0
        self._lit: tuple[object, Image.Image] = (None, Image.new("RGB", (1, 1)))

    def draw(self, pose: Pose, now: float, size: int) -> Image.Image:
        """A square picture of this many pixels."""
        self._get_ready(size)
        big = self._light(pose).copy()
        self._draw_bird(_Pen(big), pose)
        picture = big.reduce(SHARPER) if self._big == size * SHARPER else big.resize((size, size), Image.Resampling.BILINEAR)
        if pose.snore > 0.03:
            self._draw_snoring(picture, pose, now)
        return picture

    def _get_ready(self, size: int) -> None:
        """What stays the same from frame to frame is worked out once for each size."""
        if size == self._size:
            return
        self._size, self._big = size, min(size * SHARPER, max(size, LARGEST))
        self._lit = (None, self._lit[1])
        axis = np.linspace(-1, 1, 300, dtype=np.float32)  # it is soft light, so this can be small
        x, y = np.meshgrid(axis, axis)
        fade = np.clip((1 - np.hypot(x, y)) / 0.45, 0, 1)
        self._halo = Image.fromarray((255 * np.exp(-(x**2 + (y - 0.05) ** 2) / 0.32) * fade).astype(np.uint8))
        self._font = {part: _font(round(size * part)) for part in (0.05, 0.07, 0.095)}

    def _light(self, pose: Pose) -> Image.Image:
        """The background with the glow on it. That changes slowly, so most frames can use the last one again."""
        glow, colour = round(min(1.0, pose.glow) * 40) / 40, tuple(round(part / 6) * 6 for part in pose.colour)
        if self._lit[0] != (glow, colour):
            small = Image.new("RGB", self._halo.size, self._background)
            small.paste(_ints(colour), (0, 0), self._halo.point([round(value * glow) for value in range(256)]))
            self._lit = (glow, colour), small.resize((self._big, self._big), Image.Resampling.BILINEAR)
        return self._lit[1]

    # The body is measured in hundredths of the picture; the ground is at 86.

    def _draw_bird(self, pen: _Pen, pose: Pose) -> None:
        body, dark, light = pose.colour, _deeper(pose.colour), mix(pose.colour, (255, 255, 255), 0.42)
        beak = mix(mix(BEAK, body, 0.45), BEAK, pose.stands)
        comb = mix(mix(COMB, body, 0.5), COMB, pose.stands)
        legs = 13 * pose.stands
        squash = 1 + 0.018 * pose.breath * (1.5 - pose.stands) - 0.10 * (1 - pose.stands)
        wide, high = 25 + 2.6 * (1 - pose.stands) - 0.25 * pose.breath, 26 * squash
        ground = 86 - 9 * pose.hop
        middle = ground - legs - high + 2.5 * (1 - pose.stands)
        pen.turn(50, ground, pose.lean)

        # The shadow stays on the ground, and gets smaller when it hops.
        pen.oval(50, 87.5, 24 - 7 * pose.hop, 2.6, (0, 0, 0, 70), turned=False)

        if pose.stands > 0.04:
            for side in (-1, 1):
                x = 50 + 9 * side
                pen.line([(x, middle + high - 4), (x, ground - 0.5)], 2.3, beak)
                for toe in (-4.6, 0, 4.6):
                    pen.line([(x, ground - 1.2), (x + toe, ground + 0.6)], 2.1, beak)

        # Tail, comb, and then the body in front of them.
        for x, y, r in ((-3.6, 9, 4.2), (-4.6, 14, 3.7), (-2.4, 18.4, 3.2)):
            pen.oval(50 - wide * math.sqrt(max(0, 1 - (y / high) ** 2)) + x + 2.6, middle + y, r, r * 0.82, dark)
        top = middle - high
        for x, y, r in ((44.5, 1.2, 3.9), (50, -1.6, 4.9), (55.5, 1.2, 3.9)):
            pen.oval(x + pose.look, top + y, r, r * 1.15, comb)
        pen.oval(50, middle, wide, high, body)
        pen.shaded_side(50, middle, wide, high, dark)
        pen.oval(50 + 2 * pose.look, middle + 10, wide * 0.62, high * 0.5, light)

        for side in (-1, 1):
            self._draw_wing(pen, 50 + side * (wide - 5.5), middle + 2.5, side, pose.wings, dark)
        self._draw_face(pen, pose, 50 + 4.2 * pose.look, middle - 6 - 1.8 * pose.up + 2.2 * (1 - pose.stands), beak)

    @staticmethod
    def _draw_wing(pen: _Pen, x: float, y: float, side: int, lifted: float, colour) -> None:
        angle = math.radians(82 - 95 * lifted)  # from hanging down to stretched out and up
        along, across = (side * math.cos(angle), math.sin(angle)), (-math.sin(angle) * side, math.cos(angle))
        outline = []
        for step in range(28):
            turn = 2 * math.pi * step / 28
            a, b = 7.6 + 8.6 * math.cos(turn), 5.4 * math.sin(turn) * (1 - 0.28 * math.cos(turn))
            outline.append((x + a * along[0] + b * across[0], y - 5 + a * along[1] + b * across[1]))
        pen.shape(outline, colour)

    @staticmethod
    def _draw_face(pen: _Pen, pose: Pose, x: float, y: float, beak) -> None:
        for side in (-1, 1):
            eye = x + 9.4 * side
            pen.oval(eye + 3.6 * side, y + 6.8, 3.7, 2.3, (*mix(pose.colour, (255, 110, 110), 0.5), 190))
            if pose.eyes < 0.16:  # closed: a gentle curve
                pen.arc(eye, y - 0.6, 3.7, 2.6, 15, 165, 1.4, INK)
                continue
            high = 4.7 * pose.eyes
            pen.oval(eye, y, 3.9, high, INK)
            if pose.eyes > 0.5:
                shift = 1.1 * pose.look
                pen.oval(eye + 1.3 + shift * 0.5, y - high * 0.36 - 0.6 * pose.up, 1.5, 1.6, (255, 255, 255))
                pen.oval(eye - 1.3 + shift * 0.5, y + high * 0.36, 0.7, 0.7, (255, 255, 255, 200))
            if pose.worry > 0.1:
                pen.line([(eye - 3.4 * side, y - 8.6 * pose.worry), (eye + 3 * side, y - 6.4)], 1.3, INK)
        opened = 5.2 * pose.beak
        middle = y + 5.2
        if opened > 0.4:
            pen.shape([(x - 4.3, middle), (x + 4.3, middle), (x, middle + 2.6 + opened)], mix(beak, INK, 0.3))
            pen.shape([(x - 2.9, middle), (x + 2.9, middle), (x, middle + 0.9 + opened * 0.8)], (150, 44, 52))
        pen.shape([(x - 5.2, middle + 0.5), (x - 2, middle - 2.7), (x + 2, middle - 2.7), (x + 5.2, middle + 0.5), (x, middle + 4)], beak)

    def _draw_snoring(self, picture: Image.Image, pose: Pose, now: float) -> None:
        pen = ImageDraw.Draw(picture)
        for number, part in enumerate(self._font):
            age = (now / 4.2 + number / 3) % 1
            strength = pose.snore * math.sin(math.pi * age)
            x = 69 + 13 * age + 2.2 * math.sin(now * 1.1 + number * 2)
            colour = _ints(mix(self._background, (176, 208, 255), strength))
            pen.text((x / 100 * self._size, (48 - 32 * age) / 100 * self._size), "z", font=self._font[part], fill=colour, anchor="mm")


def logo(size: int) -> Image.Image:
    """Kuluchi on a dark tile with round corners: the picture of the program."""
    big = max(256, size * 2)
    bird = Chicken((22, 32, 48)).draw(Pose(YELLOW, stands=1, eyes=1), 0, big)
    edge = big * 0.8  # closer up than in the window
    bird = bird.resize((big, big), Image.Resampling.LANCZOS, (big * 0.1, big * 0.13, big * 0.1 + edge, big * 0.13 + edge))
    corners = Image.new("L", (big, big), 0)
    ImageDraw.Draw(corners).rounded_rectangle((0, 0, big - 1, big - 1), radius=big * 0.22, fill=255)
    tile = bird.convert("RGBA")
    tile.putalpha(corners)
    return tile.resize((size, size), Image.Resampling.LANCZOS)


class _Pen:
    """Draws in hundredths of the picture, leaning over with the body."""

    def __init__(self, picture: Image.Image) -> None:
        self._draw = ImageDraw.Draw(picture)
        self._picture = picture
        self._unit = picture.width / 100
        self.turn(50, 86, 0)

    def turn(self, x: float, y: float, degrees: float) -> None:
        self._centre, angle = (x, y), math.radians(degrees)
        self._cos, self._sin = math.cos(angle), math.sin(angle)

    def _at(self, x: float, y: float, turned: bool = True) -> Point:
        if turned:
            dx, dy = x - self._centre[0], y - self._centre[1]
            x, y = self._centre[0] + dx * self._cos - dy * self._sin, self._centre[1] + dx * self._sin + dy * self._cos
        return x * self._unit, y * self._unit

    def oval(self, x: float, y: float, wide: float, high: float, colour, turned: bool = True) -> None:
        # (The lean is so slight that the ovals themselves can stay upright.)
        x, y = self._at(x, y, turned)
        wide, high = wide * self._unit, high * self._unit
        if len(colour) == 3:
            self._draw.ellipse((x - wide, y - high, x + wide, y + high), fill=_ints(colour))
            return
        left, top = int(x - wide), int(y - high)  # the fourth number is how much it covers what is behind it
        cover = Image.new("L", (int(2 * wide) + 2, int(2 * high) + 2), 0)
        ImageDraw.Draw(cover).ellipse((x - wide - left, y - high - top, x + wide - left, y + high - top), fill=round(colour[3]))
        self._picture.paste(_ints(colour[:3]), (left, top), cover)

    def shaded_side(self, x: float, y: float, wide: float, high: float, colour) -> None:
        """A soft darker edge at the lower right makes the body look round."""
        x, y = self._at(x, y)
        wide, high = wide * self._unit, high * self._unit
        box = (int(x - wide), int(y - high), int(x + wide) + 1, int(y + high) + 1)
        size = (box[2] - box[0], box[3] - box[1])
        shade = _shade().resize(size, Image.Resampling.BILINEAR)
        self._picture.paste(_ints(colour), box[:2], shade)

    def shape(self, corners: list[Point], colour) -> None:
        self._draw.polygon([self._at(*corner) for corner in corners], fill=_ints(colour))

    def line(self, corners: list[Point], width: float, colour) -> None:
        points, half = [self._at(*corner) for corner in corners], width * self._unit / 2
        self._draw.line(points, fill=_ints(colour), width=round(2 * half), joint="curve")
        for x, y in (points[0], points[-1]):
            self._draw.ellipse((x - half, y - half, x + half, y + half), fill=_ints(colour))

    def arc(self, x: float, y: float, wide: float, high: float, start: float, end: float, width: float, colour) -> None:
        steps = [math.radians(start + (end - start) * i / 12) for i in range(13)]
        self.line([(x + wide * math.cos(a), y + high * math.sin(a)) for a in steps], width, colour)


_SHADE: Image.Image | None = None


def _shade() -> Image.Image:
    global _SHADE
    if _SHADE is None:
        axis = np.linspace(-1, 1, 200, dtype=np.float32)
        x, y = np.meshgrid(axis, axis)
        edge = np.clip((np.hypot(x + 0.22, y + 0.26) - 0.72) / 0.6, 0, 1) ** 1.4
        inside = np.clip((1 - np.hypot(x, y)) / 0.02, 0, 1)
        _SHADE = Image.fromarray((205 * edge * inside).astype(np.uint8))
    return _SHADE


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype("seguisb.ttf", max(8, size))
    except OSError:
        return ImageFont.load_default(max(8, size))


def mix(a, b, share: float) -> tuple[float, ...]:
    return tuple(x + (y - x) * share for x, y in zip(a[:3], b[:3]))


def _deeper(colour) -> tuple[float, ...]:
    """The same colour, stronger: for the wings and the side in the shade."""
    return tuple(246 * (value / 255) ** 1.5 for value in colour[:3])


def between(share: float) -> tuple[float, ...]:
    """From the blue of sleep (0) to the yellow of being awake (1), through a light cream instead of a muddy green."""
    cream = (238, 232, 214)
    return mix(BLUE, cream, 2 * share) if share < 0.5 else mix(cream, YELLOW, 2 * share - 1)


def _ints(colour) -> tuple[int, ...]:
    return tuple(round(min(255, max(0, value))) for value in colour)
