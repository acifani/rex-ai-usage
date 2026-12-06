import sys

if sys.version_info < (3, 9):  # noqa: UP036 - explain instead of a SyntaxError
    version = ".".join(map(str, sys.version_info[:2]))
    sys.exit(f"rex-ai-usage needs Python 3.9 or later; {sys.executable} is {version}.")

from rex_ai_usage.cli import main

raise SystemExit(main())
