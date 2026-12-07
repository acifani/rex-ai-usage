# Contributing

## Development

```sh
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run ty check src tests
```

`uv run rex-ai-usage --once` runs a [one-off check](README.md#check-without-rex) from the checkout.

Package layout in `src/rex_ai_usage`:

- `cli.py`: command-line entry point and `--once`.
- `config.py`: settings and flag parsing.
- `executables.py`: finds the Claude and Codex commands.
- `dashboard.py`: worker processes that fetch usage and the per-provider state.
- `providers/`: Claude, Codex, and OpenCode Go readers.
- `model.py`: meters, readings, and the provider error type.
- `layout.py`: pure rendering of states into lines for a given size.
- `ui.py`: curses colors, painting, and the key loop.
- `alerts.py`: threshold crossings and Program Status Protocol output.

`rex-ai-usage.lua` is the Rex plugin that validates options and opens the pane. `fix-split.lua` runs after the pane opens and corrects its height for the client's pane frame, which it caches in `$XDG_CACHE_HOME/rex-ai-usage/frames.json`.
