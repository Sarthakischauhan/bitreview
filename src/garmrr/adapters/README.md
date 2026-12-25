# adapters

Everything outside this process. An adapter knows how to talk to one system and decides nothing.

| | |
| --- | --- |
| `github/` | `pull_request.py` does all reads and writes on a pull request. `auth.py` is the only one that reads the app key. `content.py` reads files at a commit, `snapshot.py` and `archive.py` download the code |
| `symphony.py` | Runs one agent session |
| `symphony_trace.py`, `symphony_journal.py` | Follow a session live, and save its checkpoints |
| `sandbox/` | `sprites.py` for Fly, `docker.py` for this machine, `shell.py` for the command both run, `guest.py` for the program copied into a Sprite |
| `coordinator.py` | The Cloudflare Worker: the lease of a pull request, and its webhook |
| `tracing.py` | Langfuse |

Only adapters read their own credentials.
