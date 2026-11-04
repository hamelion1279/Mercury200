"""Allow ``python -m mercury200 ...``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
