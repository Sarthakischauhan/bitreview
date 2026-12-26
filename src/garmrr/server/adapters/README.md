# adapters

Everything outside this process. An adapter knows how to talk to one system and decides nothing.

| | |
| --- | --- |
| `github/` | `pull_request.py` does all reads and writes on a pull request. `auth.py` is the only one that reads the app key. `content.py` reads files at a commit, `snapshot.py` and `archive.py` download the code |
| `sandbox/` | `sprites.py` for Fly, `guest.py` for the program copied into a Sprite. Docker is in the [agent](../../agent/README.md), which can use it alone |
| `coordinator.py` | The Cloudflare Worker: the lease of a pull request, and its webhook |

Only adapters read their own credentials.
