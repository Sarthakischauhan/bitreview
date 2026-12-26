# api

| | |
| --- | --- |
| `jobs.py` | `POST /jobs`, the only route besides the health check. It checks the signature, works out which job the event asks for and passes it to `services/jobs.py` |

GitHub never calls this directly. The Cloudflare Worker in [edge](../../../../edge) receives the webhook and its queue delivers it here.
