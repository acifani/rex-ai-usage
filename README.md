# Rex AI Usage

A Rex pane that shows your Claude, Codex, and OpenCode Go subscription usage on one horizontal line.

![AI usage pane preview](preview.png)


## Install

The plugin needs Python 3.9 or later as `python3` on the machine that runs the Rex server. On macOS the built-in `/usr/bin/python3` is enough; if it asks to install the command line developer tools, accept. It installs no other dependencies.

1. Clone the repository and load it from your Rex config:

   ```sh
   git clone https://github.com/acifani/rex-ai-usage.git ~/.local/share/rex-ai-usage
   echo 'dofile(os.getenv("HOME") .. "/.local/share/rex-ai-usage/rex-ai-usage.lua").setup()' >> ~/.config/rex/init.lua
   ```

2. Run `rex config reload`.

Open the dashboard by choosing **AI Usage** in the command palette, or run `rex do ai_usage`. Choosing it again focuses the existing pane.

To install somewhere else, clone to any directory and change the path in the `dofile` line to match.

To update, run `git -C ~/.local/share/rex-ai-usage pull` and `rex config reload`.

## Providers

| Name | Provider | What it reads | What it needs |
| ---- | -------- | ------------- | ------------- |
| `claude` | Claude subscription | Claude Code's `/usage` report | The `claude` command, signed in to the account to monitor |
| `codex` | ChatGPT subscription used by Codex | The Codex app server's rate limits | The `codex` command, signed in to the account to monitor |
| `go` | OpenCode Go | The OpenCode Go usage endpoint | An [OpenCode Go key](#opencode-go-key) |

Reading Claude or Codex usage does not start a model turn.

### OpenCode Go key

Save a key with access to your [OpenCode Go subscription](https://opencode.ai/docs/console/go#usage) in `~/.config/rex-ai-usage/opencode-go-key`, readable only by you:

```sh
mkdir -p ~/.config/rex-ai-usage
touch ~/.config/rex-ai-usage/opencode-go-key
chmod 600 ~/.config/rex-ai-usage/opencode-go-key
```

Then paste the key into that file on one line.

`OPENCODE_GO_API_KEY` in the environment works too. Don't put the key in `init.lua`.

### Choosing providers

The dashboard shows the providers that are set up: Claude and Codex when their command is found, OpenCode Go when a key is set. It checks when it opens. If none is set up, it shows all three with what each one is missing.

To pick the providers yourself, list them in display order. A listed provider that isn't set up shows `not installed` or `no key` in place of its meters.

```lua
dofile(os.getenv("HOME") .. "/.local/share/rex-ai-usage/rex-ai-usage.lua").setup({
  providers = { "claude", "codex" },
})
```

## Options

`setup()` takes one table, and `rex config check` reports unknown options and invalid values.

| Option      | Type             | Default                      | Meaning |
| ----------- | ---------------- | ---------------------------- | ------- |
| `path`      | string           | the directory of `rex-ai-usage.lua` | Absolute path of the checkout. Needed only if `rex-ai-usage.lua` is loaded from outside the checkout. |
| `python`    | string           | `"python3"`                  | Python command or absolute path. Must be 3.9 or later. |
| `refresh`   | integer          | `300`                        | Seconds between refreshes, from 30 to 86400. |
| `providers` | list of strings  | the providers that are set up | Providers to show, in display order. Non-empty, no duplicates. See [Choosing providers](#choosing-providers). |
| `warn`      | number           | `75`                         | Percent used at which a meter turns yellow. |
| `critical`  | number           | `90`                         | Percent used at which a meter turns red. `0 < warn < critical <= 100`. |
| `alerts`    | boolean          | `true`                       | Alert when a meter crosses a threshold. |
| `bell`      | boolean          | `true`                       | Ring the terminal bell with each alert. |
| `env`       | table of string to string | `{}`                | Extra environment variables for the dashboard process, such as `{ PATH = "/opt/tools/bin:/usr/bin:/bin" }`. The plugin sets `PYTHONPATH`, and `env` cannot override it. |

```lua
dofile(os.getenv("HOME") .. "/.local/share/rex-ai-usage/rex-ai-usage.lua").setup({
  python = "/usr/bin/python3",
  refresh = 600,
  providers = { "claude", "codex" },
  warn = 60,
  critical = 85,
  alerts = true,
  bell = false,
})
```

These map to the command-line flags `--refresh`, `--providers`, `--warn`, `--critical`, `--no-alerts`, and `--no-bell`. `--once` is described under [Check without Rex](#check-without-rex).

## Reading the display

- **Colors:** green below `warn`, yellow from `warn`, red from `critical` or when the limit is reached. A meter at its limit also shows the word `limit`, or `!` after its percent, as in `100%!`, when there is no room for the word.
- **Windows:** short labels such as `5h`, `7d`, `30d`, and `7d Sonnet` for a window limited to one model.
- **Countdowns:** the time until the window resets, such as `4h 45m` or `5d 9h`. Where a provider gives only reset text, that text is shown.
- **Pace marker:** a vertical bar `│` on a meter shows how far into its window you are. It appears when the provider gives both the reset time and the window length. The details view (`?`) adds the elapsed percent to the reset time.
- **Status words:** `stale` means the last refresh failed and the meters come from an earlier reading. `cached` means the provider returned its last-known usage.
- **Errors:** a provider with no reading shows a short word in place of its meters: `no key`, `bad key`, `key rejected`, `sign in`, `bad report`, `update Claude`, `cooling down`, `rate limited`, `offline`, `timed out`, `not installed`, `failed`, or `error`. Press `?` for the full message.
- **Narrow panes:** bars shrink first, then countdowns, bars, and long names are dropped. After that the least-used meters are hidden and a dim `+N` counts them. A limited meter is never hidden while a non-limited one is shown, and it keeps its limit marker at every width.
- **ASCII fallback:** without a UTF-8 locale the dashboard draws bars and separators with ASCII characters.

Keys:

| Key | Action |
| --- | ------ |
| `r` | Refresh now |
| `?` | Toggle the details view: full window names, wider bars, reset times, update times, full error messages, and a legend |
| `Esc` | Leave the details view |
| arrows, `PgUp`, `PgDn`, `Home`, `End` | Scroll the details view |
| `q` | Close the dashboard |

The dashboard fetches when it opens and then every `refresh` seconds. Closing it clears its readings.

## Alerts

The first reading of each provider after the dashboard opens sets a silent baseline. After that, a meter alerts when it climbs past `warn`, `critical`, or its limit, once for each. A meter can alert again after it drops back below the threshold, for example after a reset. Stale and cached readings never alert and do not set the baseline.

Alerts use the [Program Status Protocol](https://www.superlogical.com/rex/docs/build/program-status). The dashboard sends an OSC 7501 report with `state=done` and `app=rex-ai-usage`, which Rex shows as a session indicator and tab symbol. It also rings the terminal bell unless `bell = false`. There is no desktop notification, and terminals other than Rex ignore OSC 7501.

## Pane size

The dashboard opens as a 3-row strip across the bottom of the window: meters on the first row, reset countdowns and status words on the second, and key hints on the third. The first time you open it in a Rex client, the strip may change height once, just after it appears.

Drag the border to resize it. At 2 rows the key hints are dropped, and at 1 row the countdowns and status words join the meter line when there is room. Rows past 3 stay empty in the normal view and give the details view (`?`) more room.

## Check without Rex

`--once` fetches every provider, prints the details view as plain text, and exits. It exits with status 0 if at least one provider returned a reading. Pass `--providers` to check only some of them.

```sh
PYTHONPATH=~/.local/share/rex-ai-usage/src python3 -m rex_ai_usage --once
```

## Troubleshooting

Run [`--once`](#check-without-rex) from a terminal to see what the dashboard finds.

**`not installed` in Rex, but the CLI works in your terminal.** The pane reads your login shell's profile (`~/.zprofile`, `~/.bash_profile`, `~/.profile`) but not `~/.zshrc` or `~/.bashrc`. Move the `PATH` change that finds the CLI into your profile, or pass it with `env = { PATH = "..." }` in `setup()`. The dashboard also searches `~/.local/bin`, `~/.npm-global/bin`, `~/.bun/bin`, `/opt/homebrew/bin`, and `/usr/local/bin`. Press `?` to see the directories searched.

**The pane opens at the wrong height.** The plugin sets the height with the `rex` command, so `rex` must be on the Rex server's `PATH`. You can also drag the border to resize the pane.

**The pane closes right away or reports a Python error.** `python3` in your login shell is missing or older than 3.9. Install a newer Python, or set `python = "/absolute/path/to/python3"` in `setup()`.

## How it works

The dashboard reads [Claude Code's `/usage`](https://code.claude.com/docs/en/costs#using-the-usage-command), the [Codex app server](https://developers.openai.com/codex/app-server/), and the [OpenCode Go usage endpoint](https://opencode.ai/docs/console/go#usage). A change to the text format of Claude's `/usage` report can break parsing.

## Contributing

To work on the plugin, see [CONTRIBUTING.md](CONTRIBUTING.md).
