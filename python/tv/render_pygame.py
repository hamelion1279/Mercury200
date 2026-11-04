"""Pygame renderer for the TV shell.

Draws at a fixed design resolution (1920x1080) and scales to whatever the
display reports, so the layout is identical on a TV, a set-top box and the
headless preview.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Callable

import pygame

from .config import AppEntry
from .core import (
    ABOUT_SCREEN,
    APPS_COLUMNS,
    APPS_SCREEN,
    HOME_SCREEN,
    METER_SCREEN,
    PLAYER_SCREEN,
    SETTINGS_SCREEN,
    TVShell,
)

DESIGN_WIDTH = 1920
DESIGN_HEIGHT = 1080

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)

THEMES: dict[str, dict[str, tuple[int, int, int] | str]] = {
    "dark": {
        "bg_top": (14, 19, 26),
        "bg_bottom": (6, 9, 13),
        "glow": (41, 98, 255),
        "text": (232, 238, 245),
        "muted": (128, 142, 160),
        "card": (26, 33, 44),
        "card_hi": (34, 43, 57),
        "border": (52, 63, 80),
        "accent": (61, 220, 151),
        "danger": (255, 107, 107),
    },
    "light": {
        "bg_top": (238, 242, 248),
        "bg_bottom": (216, 223, 233),
        "glow": (120, 160, 255),
        "text": (24, 30, 40),
        "muted": (110, 124, 142),
        "card": (255, 255, 255),
        "card_hi": (245, 248, 252),
        "border": (206, 214, 226),
        "accent": (0, 150, 100),
        "danger": (200, 60, 60),
    },
}


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


class PygameRenderer:
    """Renders a :class:`TVShell` onto a pygame surface."""

    def __init__(
        self,
        width: int = DESIGN_WIDTH,
        height: int = DESIGN_HEIGHT,
        fullscreen: bool = False,
        headless: bool = False,
        design_size: tuple[int, int] = (DESIGN_WIDTH, DESIGN_HEIGHT),
    ) -> None:
        flags = 0
        if headless:
            import os

            os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        if fullscreen:
            flags |= pygame.FULLSCREEN
        if not pygame.get_init():
            pygame.init()
        self.window_size = (width, height)
        self.design_size = design_size
        self.fullscreen = fullscreen
        self.window = pygame.display.set_mode(self.window_size, flags)
        self.surface = pygame.Surface(self.design_size).convert()
        self.clock = pygame.time.Clock()
        self._fonts: dict[tuple[int, bool], pygame.font.Font] = {}
        self._backgrounds: dict[str, pygame.Surface] = {}
        pygame.display.set_caption("Mercury TV Shell")

    # ------------------------------------------------------------------
    # fonts & theme
    # ------------------------------------------------------------------
    def font(self, size: int, bold: bool = False) -> pygame.font.Font:
        key = (size, bold)
        if key not in self._fonts:
            name = FONT_CANDIDATES[1 if bold else 0]
            try:
                self._fonts[key] = pygame.font.Font(name, size)
            except (FileNotFoundError, OSError):
                font = pygame.font.SysFont("dejavusans", size)
                font.set_bold(bold)
                self._fonts[key] = font
        return self._fonts[key]

    def theme(self, shell: TVShell) -> dict[str, tuple[int, int, int] | str]:
        return THEMES.get(str(shell.config.get("theme") or "dark"), THEMES["dark"])

    def background(self, theme: dict[str, tuple[int, int, int] | str]) -> pygame.Surface:
        name = str(theme["glow"])
        if name not in self._backgrounds:
            width, height = self.design_size
            surface = pygame.Surface(self.design_size).convert()
            top = theme["bg_top"]
            bottom = theme["bg_bottom"]
            for y in range(height):
                ratio = y / max(1, height - 1)
                surface.fill(
                    (
                        int(top[0] + (bottom[0] - top[0]) * ratio),
                        int(top[1] + (bottom[1] - top[1]) * ratio),
                        int(top[2] + (bottom[2] - top[2]) * ratio),
                    ),
                    (0, y, width, 1),
                )
            glow = pygame.Surface((width, height), pygame.SRCALPHA)
            radius = int(height * 0.9)
            pygame.draw.circle(
                glow, (theme["glow"] + (28,)), (-int(width * 0.1), -int(height * 0.2)), radius
            )
            surface.blit(glow, (0, 0), special_flags=pygame.BLEND_RGB_ADD)
            self._backgrounds[name] = surface
        return self._backgrounds[name]

    # ------------------------------------------------------------------
    # primitives
    # ------------------------------------------------------------------
    def text(
        self,
        target: pygame.Surface,
        message: str,
        size: int,
        color: tuple[int, int, int],
        pos: tuple[int, int],
        bold: bool = False,
        anchor: str = "topleft",
    ) -> pygame.Rect:
        font = self.font(size, bold)
        image = font.render(message, True, color)
        rect = image.get_rect(**{anchor: pos})
        target.blit(image, rect)
        return rect

    def card(
        self,
        target: pygame.Surface,
        rect: pygame.Rect,
        theme: dict[str, tuple[int, int, int] | str],
        focused: bool = False,
        accent: tuple[int, int, int] | None = None,
        radius: int = 24,
    ) -> None:
        if focused:
            glow = pygame.Surface(
                (rect.width + 40, rect.height + 40), pygame.SRCALPHA
            )
            pygame.draw.rect(
                glow,
                (*(accent or theme["accent"]), 60),
                glow.get_rect(),
                border_radius=radius + 12,
            )
            target.blit(glow, (rect.x - 20, rect.y - 20))

        pygame.draw.rect(target, theme["card"], rect, border_radius=radius)
        pygame.draw.rect(
            target,
            (accent or theme["accent"]) if focused else theme["border"],
            rect,
            width=3 if focused else 1,
            border_radius=radius,
        )

    def monogram(
        self,
        target: pygame.Surface,
        app: AppEntry,
        center: tuple[int, int],
        radius: int,
        theme: dict[str, tuple[int, int, int] | str],
    ) -> None:
        accent = _hex_to_rgb(app.accent)
        pygame.draw.circle(target, accent, center, radius)
        self.text(
            target,
            app.monogram,
            int(radius * 0.85),
            (12, 16, 22),
            center,
            bold=True,
            anchor="center",
        )

    # ------------------------------------------------------------------
    # screens
    # ------------------------------------------------------------------
    def draw(self, shell: TVShell) -> None:
        theme = self.theme(shell)
        self.surface.blit(self.background(theme), (0, 0))
        pulse = 0.5 + 0.5 * math.sin(pygame.time.get_ticks() / 420.0)

        self._status_bar(shell, theme, pulse)

        if shell.screen == HOME_SCREEN:
            self._draw_home(shell, theme)
        elif shell.screen == APPS_SCREEN:
            self._draw_apps(shell, theme)
        elif shell.screen == SETTINGS_SCREEN:
            self._draw_settings(shell, theme)
        elif shell.screen == METER_SCREEN:
            self._draw_meter(shell, theme, pulse)
        elif shell.screen == PLAYER_SCREEN:
            self._draw_player(shell, theme)
        elif shell.screen == ABOUT_SCREEN:
            self._draw_about(shell, theme)

        self._footer(shell, theme)

        if self.window_size != self.design_size:
            pygame.transform.smoothscale(self.surface, self.window_size, self.window)
        else:
            self.window.blit(self.surface, (0, 0))
        pygame.display.flip()

    # -- shared chrome --------------------------------------------------
    def _status_bar(
        self, shell: TVShell, theme: dict[str, tuple[int, int, int] | str], pulse: float
    ) -> None:
        strings = shell.strings
        now: dt.datetime = shell.now
        use24 = shell.config.get("clock24") == "24ч"
        clock = now.strftime("%H:%M" if use24 else "%I:%M %p").lstrip("0")
        self.text(self.surface, clock, 54, theme["text"], (120, 44), bold=True)
        self.text(
            self.surface,
            now.strftime("%A, %d %B").capitalize(),
            26,
            theme["muted"],
            (124, 108),
        )

        meter = shell.meter
        if meter.connected and meter.power is not None:
            label = "%.0f В · %.1f А · %.0f Вт" % (
                meter.voltage or 0,
                meter.current or 0,
                meter.power,
            )
            color = theme["accent"]
        else:
            label = strings["meter_offline"] if not meter.demo else strings["meter_demo"]
            color = theme["muted"] if meter.demo else theme["danger"]

        pill = pygame.Rect(0, 0, self.font(26).size(label)[0] + 76, 56)
        pill.topright = (DESIGN_WIDTH - 120, 54)
        pygame.draw.rect(
            self.surface,
            theme["card"],
            pill,
            border_radius=28,
        )
        dot_color = (*color, 255)
        pygame.draw.circle(
            self.surface,
            dot_color,
            (pill.x + 34, pill.centery),
            8 if not meter.connected else int(7 + 2 * pulse),
        )
        self.text(
            self.surface,
            label,
            26,
            theme["text"],
            (pill.x + 56, pill.centery),
            anchor="midleft",
        )

    def _footer(self, shell: TVShell, theme: dict[str, tuple[int, int, int] | str]) -> None:
        self.text(
            self.surface,
            shell.strings["hint"],
            26,
            theme["muted"],
            (DESIGN_WIDTH // 2, DESIGN_HEIGHT - 44),
            anchor="center",
        )
        toast = shell.toast
        if toast:
            width = self.font(26).size(toast)[0] + 60
            rect = pygame.Rect(0, 0, width, 56)
            rect.midbottom = (DESIGN_WIDTH // 2, DESIGN_HEIGHT - 76)
            pygame.draw.rect(self.surface, theme["card_hi"], rect, border_radius=28)
            pygame.draw.rect(self.surface, theme["border"], rect, width=1, border_radius=28)
            self.text(
                self.surface, toast, 26, theme["text"], rect.center, anchor="center"
            )

    # -- home -----------------------------------------------------------
    def _draw_home(self, shell: TVShell, theme: dict[str, tuple[int, int, int] | str]) -> None:
        self.text(self.surface, shell.greeting, 64, theme["text"], (120, 190), bold=True)
        self.text(
            self.surface,
            "Haier 32 Smart TV S2 Pro · Android TV 11",
            28,
            theme["muted"],
            (124, 268),
        )

        top = 360
        for row_index, (title, apps) in enumerate(shell.rows):
            if not apps:
                continue
            big = row_index == 0
            height = 220 if big else 170
            width = 396
            gap = 32
            visible = 4

            self.text(
                self.surface,
                title.upper(),
                24,
                theme["muted"],
                (120, top),
                bold=True,
            )
            top += 44

            start = 0
            if shell.row == row_index:
                start = max(0, min(shell.col - (visible - 1), len(apps) - visible))
                start = max(0, start)
            for slot, app in enumerate(apps[start : start + visible]):
                rect = pygame.Rect(120 + slot * (width + gap), top, width, height)
                focused = shell.row == row_index and (start + slot) == shell.col
                if focused:
                    rect.inflate_ip(16, 16)
                self.card(
                    self.surface,
                    rect,
                    theme,
                    focused,
                    _hex_to_rgb(app.accent),
                    radius=28,
                )
                self.monogram(
                    self.surface,
                    app,
                    (rect.x + 78, rect.y + (86 if big else 66)),
                    44 if big else 36,
                    theme,
                )
                self.text(
                    self.surface,
                    app.title,
                    34 if big else 28,
                    theme["text"],
                    (rect.x + 78, rect.y + (150 if big else 116)),
                    bold=True,
                )
                self.text(
                    self.surface,
                    app.subtitle,
                    24,
                    theme["muted"],
                    (rect.x + 78, rect.y + (192 if big else 152)),
                )
            top += height + 64

    # -- apps -----------------------------------------------------------
    def _draw_apps(self, shell: TVShell, theme: dict[str, tuple[int, int, int] | str]) -> None:
        strings = shell.strings
        self.text(
            self.surface, strings["apps_title"], 58, theme["text"], (120, 176), bold=True
        )
        apps = shell.catalog
        width, height, gap = 320, 168, 32
        rows_visible = 3
        columns = APPS_COLUMNS

        top = 300
        for slot in range(rows_visible * columns):
            index = slot
            if index >= len(apps):
                break
            app = apps[index]
            rect = pygame.Rect(
                120 + (slot % columns) * (width + gap),
                top + (slot // columns) * (height + gap),
                width,
                height,
            )
            focused = index == shell.apps_index
            if focused:
                rect.inflate_ip(14, 14)
            self.card(self.surface, rect, theme, focused, _hex_to_rgb(app.accent), radius=24)
            self.monogram(self.surface, app, (rect.x + 66, rect.y + 62), 34, theme)
            self.text(
                self.surface, app.title, 28, theme["text"], (rect.x + 66, rect.y + 108), bold=True
            )
            self.text(
                self.surface, app.subtitle, 22, theme["muted"], (rect.x + 66, rect.y + 144)
            )

    # -- settings -------------------------------------------------------
    def _draw_settings(self, shell: TVShell, theme: dict[str, tuple[int, int, int] | str]) -> None:
        strings = shell.strings
        self.text(
            self.surface, strings["settings_title"], 58, theme["text"], (120, 176), bold=True
        )
        top = 280
        for index, (key, label, value) in enumerate(shell.settings_view()):
            rect = pygame.Rect(120, top, 1180, 78)
            focused = index == shell.settings_index
            self.card(
                self.surface,
                rect,
                theme,
                focused,
                theme["accent"],
                radius=18,
            )
            self.text(
                self.surface,
                label,
                30,
                theme["text"] if focused else theme["muted"],
                (rect.x + 40, rect.centery),
                anchor="midleft",
            )
            self.text(
                self.surface,
                str(value),
                30,
                theme["accent"] if focused else theme["text"],
                (rect.right - 40, rect.centery),
                bold=focused,
                anchor="midright",
            )
            if focused:
                self.text(
                    self.surface, "‹", 34, theme["muted"], (rect.right - 96, rect.centery),
                    anchor="midright",
                )
                self.text(
                    self.surface, "›", 34, theme["muted"], (rect.right - 74, rect.centery),
                    anchor="midright",
                )
            top += 92

    # -- meter ----------------------------------------------------------
    def _draw_meter(
        self,
        shell: TVShell,
        theme: dict[str, tuple[int, int, int] | str],
        pulse: float,
    ) -> None:
        strings = shell.strings
        meter = shell.meter
        self.text(
            self.surface, strings["meter_title"], 58, theme["text"], (120, 176), bold=True
        )

        if not meter.connected:
            self.text(
                self.surface,
                meter.error or strings["meter_offline"],
                32,
                theme["danger"],
                (124, 256),
            )

        stats = (
            (strings["voltage"], "%.1f" % (meter.voltage or 0), "В"),
            (strings["current"], "%.2f" % (meter.current or 0), "А"),
            (strings["power"], "%.0f" % (meter.power or 0), "Вт"),
        )
        for slot, (label, value, unit) in enumerate(stats):
            rect = pygame.Rect(120 + slot * 420, 320, 388, 220)
            self.card(self.surface, rect, theme, slot == 2, theme["accent"], radius=28)
            self.text(self.surface, label, 26, theme["muted"], (rect.x + 36, rect.y + 34))
            self.text(
                self.surface, value, 84, theme["text"], (rect.x + 36, rect.y + 74), bold=True
            )
            self.text(
                self.surface,
                unit,
                30,
                theme["muted"],
                (rect.x + 44 + self.font(84, True).size(value)[0], rect.y + 126),
                anchor="midleft",
            )

        # tariff bars
        self.text(
            self.surface, strings["tariffs"], 30, theme["text"], (120, 600), bold=True
        )
        tariffs = list(meter.tariffs.items()) or [("T1", 0), ("T2", 0), ("T3", 0), ("T4", 0)]
        maximum = max((float(value) for _, value in tariffs), default=1.0) or 1.0
        top = 656
        for name, value in tariffs:
            self.text(self.surface, name, 26, theme["muted"], (120, top))
            track = pygame.Rect(200, top + 2, 900, 26)
            pygame.draw.rect(self.surface, theme["card"], track, border_radius=13)
            filled = track.copy()
            filled.width = max(6, int(track.width * float(value) / maximum))
            pygame.draw.rect(self.surface, theme["accent"], filled, border_radius=13)
            self.text(
                self.surface,
                "%s кВт·ч" % value,
                26,
                theme["text"],
                (track.right + 24, track.centery),
                anchor="midleft",
            )
            top += 52

        info = [
            (strings["serial"], meter.serial or "—"),
            (strings["version"], meter.version or "—"),
            (strings["updated"], meter.updated_at.strftime("%H:%M:%S") if meter.updated_at else "—"),
            ("Опросов", str(meter.polls)),
        ]
        top = 656
        for label, value in info:
            self.text(self.surface, label, 24, theme["muted"], (1220, top))
            self.text(self.surface, value, 26, theme["text"], (1220, top + 28))
            top += 80

        if meter.connected:
            pygame.draw.circle(
                self.surface,
                theme["accent"],
                (DESIGN_WIDTH - 140, 200),
                int(10 + 4 * pulse),
            )

    # -- player ---------------------------------------------------------
    def _draw_player(self, shell: TVShell, theme: dict[str, tuple[int, int, int] | str]) -> None:
        result = shell.last_launch
        self.text(
            self.surface, shell.strings["player_title"], 58, theme["text"], (120, 176), bold=True
        )
        if result is None:
            return
        rect = pygame.Rect(0, 0, 760, 320)
        rect.center = (DESIGN_WIDTH // 2, 560)
        self.card(self.surface, rect, theme, True, _hex_to_rgb(result.app.accent), radius=32)
        self.monogram(
            self.surface,
            result.app,
            (rect.centerx, rect.y + 110),
            56,
            theme,
        )
        self.text(
            self.surface,
            result.app.title,
            46,
            theme["text"],
            (rect.centerx, rect.y + 196),
            bold=True,
            anchor="center",
        )
        self.text(
            self.surface,
            result.message,
            28,
            theme["accent"] if result.ok else theme["danger"],
            (rect.centerx, rect.y + 256),
            anchor="center",
        )

    # -- about ----------------------------------------------------------
    def _draw_about(self, shell: TVShell, theme: dict[str, tuple[int, int, int] | str]) -> None:
        self.text(
            self.surface, shell.strings["about_title"], 58, theme["text"], (120, 176), bold=True
        )
        rect = pygame.Rect(120, 280, 1180, 560)
        self.card(self.surface, rect, theme, False, theme["accent"], radius=28)
        top = rect.y + 48
        for label, value in shell.about_rows():
            self.text(self.surface, label, 28, theme["muted"], (rect.x + 56, top))
            self.text(self.surface, value, 28, theme["text"], (rect.x + 520, top))
            top += 62

    # ------------------------------------------------------------------
    def tick(self, fps: int = 30) -> None:
        self.clock.tick(fps)

    def close(self) -> None:
        pygame.quit()


def key_action(event_key: int) -> str | None:
    """Map a pygame key code onto a remote-control action."""
    mapping = {
        pygame.K_UP: "UP",
        pygame.K_DOWN: "DOWN",
        pygame.K_LEFT: "LEFT",
        pygame.K_RIGHT: "RIGHT",
        pygame.K_RETURN: "OK",
        pygame.K_KP_ENTER: "OK",
        pygame.K_SPACE: "OK",
        pygame.K_ESCAPE: "BACK",
        pygame.K_BACKSPACE: "BACK",
        pygame.K_h: "HOME",
        pygame.K_HOME: "HOME",
    }
    return mapping.get(event_key)


def make_shell_factory() -> Callable[[], TVShell]:  # pragma: no cover - trivial
    from .core import TVShell

    return TVShell
