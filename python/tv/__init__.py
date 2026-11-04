"""Mercury TV Shell — a Python home screen for Android TV / set-top boxes."""

from .core import TVShell, MeterState
from .config import AppEntry, Config, default_apps

__all__ = ["TVShell", "MeterState", "AppEntry", "Config", "default_apps"]
