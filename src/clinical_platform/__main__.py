"""Allow invoking the CLI via `python -m clinical_platform`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
