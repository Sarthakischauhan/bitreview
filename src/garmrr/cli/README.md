# cli

The `garmrr` command. `__init__.py` holds the subcommands and their options. A subcommand imports the server only when it needs it, so `garmrr review --local` runs on the agent alone.

| | |
| --- | --- |
| `local.py` | Reviews the changes in this checkout with the agent alone, without the server |
| `pull_request.py` | Reviews a pull request in this process, or sends an event to a running Worker |
| `checks.py` | `doctor` checks the settings, `sandbox-check` tries a real Fly Sprite |

[How garmrr works](../../../docs/architecture.md#command-line) lists every command.
