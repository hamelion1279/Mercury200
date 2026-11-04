"""Entry point of the TV shell.

    python -m tv.main                      # full screen on the attached display
    python -m tv.main --headless --web 8000 # browser preview with keyboard remote
    python -m tv.main --shots shots/        # write a PNG of every screen
"""

from __future__ import annotations

import argparse
import os
import queue
import sys
from pathlib import Path

from .config import Config, default_apps
from .core import (
    ABOUT_SCREEN,
    APPS_SCREEN,
    HOME_SCREEN,
    METER_SCREEN,
    SETTINGS_SCREEN,
    TVShell,
)
from .meter import MeterService, client_from_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mercury-tv", description="Mercury TV Shell")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--headless", action="store_true", help="SDL dummy driver")
    parser.add_argument("--web", type=int, metavar="PORT", help="serve the MJPEG preview")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--demo", action="store_true", help="force the virtual meter")
    parser.add_argument("--no-launch", action="store_true", help="never start real apps")
    parser.add_argument("--adb", help="adb target (host:port) for launching apps")
    parser.add_argument("--shots", metavar="DIR", help="save every screen as PNG and exit")
    parser.add_argument(
        "--termux",
        action="store_true",
        help="render with native Android widgets (Termux:GUI) instead of pygame",
    )
    return parser


def build_shell(args: argparse.Namespace) -> TVShell:
    from .apps import Launcher

    config = Config.load()
    if args.demo:
        config.set("meter_port", "демо")

    mode = "dry" if args.no_launch else ("android" if args.adb else "auto")
    launcher = Launcher(mode=mode, adb_target=args.adb, player=str(config.get("player")))
    return TVShell(config=config, apps=default_apps(), launcher=launcher)


def run(args: argparse.Namespace) -> int:
    if args.headless or args.shots:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

    from .render_pygame import PygameRenderer, key_action

    renderer = PygameRenderer(
        width=args.width,
        height=args.height,
        fullscreen=args.fullscreen,
        headless=args.headless or bool(args.shots),
    )
    shell = build_shell(args)

    interval = float(shell.config.get("poll_interval") or 5)
    meter = MeterService(
        shell,
        client_factory=lambda: client_from_config(shell.config),
        interval=interval,
    )
    meter.poll_once()

    if args.termux:
        from .render_termux import run as run_termux

        meter.start()
        try:
            return run_termux(shell)
        finally:
            meter.stop()

    if args.shots:
        write_screenshots(shell, renderer, Path(args.shots))
        renderer.close()
        return 0

    meter.start()

    actions: "queue.Queue[str]" = queue.Queue()
    frames = None
    if args.web:
        from .webpreview import FrameStore, PreviewServer, encode_jpeg

        frames = FrameStore()
        server = PreviewServer(
            frames,
            actions,
            state_provider=lambda: {
                "screen": shell.screen,
                "meter": shell.meter.status,
                "theme": shell.config.get("theme"),
            },
            host=args.host,
            port=args.web,
        )
        server.start()
        print("Превью: http://%s:%d/" % (args.host, args.web), flush=True)

    import pygame

    try:
        while True:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return 0
                if event.type == pygame.KEYDOWN:
                    if event.key in (pygame.K_q, pygame.K_F4):
                        return 0
                    action = key_action(event.key)
                    if action:
                        shell.handle(action)

            while not actions.empty():
                shell.handle(actions.get())

            shell.tick()
            renderer.draw(shell)

            if frames is not None:
                from .webpreview import encode_jpeg

                frames.publish(encode_jpeg(renderer.surface))

            renderer.tick(args.fps)
    except KeyboardInterrupt:
        return 0
    finally:
        meter.stop()
        renderer.close()
    return 0


def write_screenshots(shell: TVShell, renderer: object, directory: Path) -> None:
    """Render every screen once and save it — handy for docs and reviews."""
    import pygame

    directory.mkdir(parents=True, exist_ok=True)

    shots = [
        (HOME_SCREEN, "home"),
        (APPS_SCREEN, "apps"),
        (SETTINGS_SCREEN, "settings"),
        (METER_SCREEN, "meter"),
        (ABOUT_SCREEN, "about"),
    ]
    for screen, name in shots:
        shell.screen = screen
        shell.tick()
        renderer.draw(shell)  # type: ignore[attr-defined]
        pygame.image.save(renderer.surface, str(directory / ("%s.png" % name)))  # type: ignore[attr-defined]
        print("сохранено:", directory / ("%s.png" % name))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run(args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
