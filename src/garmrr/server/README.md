# server

garmrr as a GitHub App. It takes a job, prepares the code, gives it to the [agent](../agent/README.md) and posts what comes back. The agent knows nothing about this package.

| | |
| --- | --- |
| `app.py` | Starts the server: settings check, routes, health and Sprite cleanup |
| `settings.py` | What the server adds to the agent's settings |
| `api/` | The one route, `/jobs` |
| `services/` | What garmrr does: decide on a review, run it, post it, answer replies |
| `adapters/` | GitHub, Fly Sprites and the Cloudflare Worker |
| `repositories/` | Everything stored in SQLite |
| `models/` | Rules and wording that need GitHub's ideas, such as commands and the verdict |

Calls go one way: `api` → `services` → `adapters` and `repositories`. Everyone may use `models`. Only `services` runs the agent.
