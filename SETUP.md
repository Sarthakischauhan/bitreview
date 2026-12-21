# Setup

## Start locally

Install Python 3.12+, uv, ripgrep and npm. From the checkout run `./local.sh`. The demo starts workerd, the backend and the agent, sends a signed fixture, prints the captured review and exits. GitHub and model calls are simulated.

For an existing app such as Garmrr, keep your current secrets. On a fresh checkout run:

```sh
uv sync --locked --all-extras
source .venv/bin/activate
garmrr init
```

Set `APP_ID`, `BOT_LOGIN`, the matching `WEBHOOK_SECRET` and a model API key in `.env`. Save the app key as `app.pem` in the checkout root. No user OAuth login is needed. Use `.env.example` for optional settings. Keep `PUBLISH=false` for a dry run.

```sh
garmrr doctor
./local.sh --real
# In another terminal
cloudflared tunnel --url http://127.0.0.1:8787
```

Point the app webhook at the tunnel URL followed by `/webhook`. Install the app on the target repositories and open a non-draft PR. Check `.venv/bin/garmrr logs --follow`. To post, set `PUBLISH=true`, restart the launcher and comment `/garmrr review`. Dry runs still use model credits. Stop with Ctrl+C.

The local launcher reads `.env` and keeps `reviews.sqlite3` in the checkout. The Compose and Fly alternatives below expose the signed backend directly on port 8080. Keep port 8000 private.

## 1. Register the GitHub App

1. Open [this prefilled form](https://github.com/settings/apps/new?name=garmrr&url=https://github.com/Sarthakischauhan/garmrr&public=false&webhook_active=true&pull_requests=write&contents=read&issues=read&events[]=pull_request&events[]=issue_comment&events[]=pull_request_review_comment). Pick a unique name.
2. Fill in **Webhook URL** later (step 4); put any placeholder such as `https://example.com/webhook` for now.
3. **Webhook secret:** run `openssl rand -hex 32` and paste the result. Keep it for `WEBHOOK_SECRET`.
4. Check the form shows these, then create the app:

| Setting | Value |
| --- | --- |
| Pull requests | Read and write |
| Contents | Read |
| Issues | Read |
| Metadata | Read (mandatory) |
| Events | Pull request, Issue comment, Pull request review comment |

5. On the app page note the **App ID** and the **slug** in the public link. `BOT_LOGIN` is `<slug>[bot]`, which is `garmrr[bot]` for the `garmrr` app.
6. Under **Display information**, upload `assets/garmrr-512.png` as the logo and set the badge background to `#6D3FD9`.
7. **Generate a private key** and save the downloaded file as `app.pem` in this folder.
8. **Install App** on the repositories to review.

An existing app from the polling version works too: turn on webhooks, add the three events and Issues read.

## 2. Model key

`REVIEW_MODEL` picks the model as `provider:model`. Set the matching key.

| Model | Key |
| --- | --- |
| `openai:gpt-5.4-mini` (default) | `OPENAI_API_KEY` |
| `anthropic:claude-sonnet-5-5` | `ANTHROPIC_API_KEY` |

## 3a. Run on Fly.io (always on)

Needs [flyctl](https://fly.io/docs/flyctl/install/) and a Fly account. One always-on 1 GB machine with a 1 GB volume runs both services, so the GitHub key and the model key share that machine; use Docker Compose when you want them in separate containers.

```sh
fly launch --no-deploy --copy-config --name <your-app-name>
fly volumes create garmrr_data --size 1
fly secrets set APP_ID=<id> BOT_LOGIN='garmrr[bot]' WEBHOOK_SECRET=<secret> \
  OPENAI_API_KEY=<key> APP_PRIVATE_KEY="$(cat app.pem)"
fly deploy
```

Your webhook URL is `https://<your-app-name>.fly.dev/webhook`. Logs: `fly logs`.

## 3b. Run on your machine

```sh
cp .env.example .env        # fill it in
docker compose up -d --build
cloudflared tunnel --url http://localhost:8080
```

The tunnel prints an `https://….trycloudflare.com` address; your webhook URL is that address plus `/webhook`. Quick tunnels change on restart, so update the app each time or use a named tunnel. Logs: `docker compose logs -f worker agent`.

## 4. Connect the webhook

In the app settings set **Webhook URL** to the address from step 3 and save. Under **Advanced**, the ping delivery should show `202`.

## 5. First review

1. Open or push to a PR on an installed repository.
2. Check the logs for `queued` and then `findings dry run`.
3. Set `PUBLISH=true` (`fly secrets set PUBLISH=true` or edit `.env` and `docker compose up -d`) and push again, or comment `/garmrr`.

```mermaid
sequenceDiagram
    participant G as GitHub
    participant B as Garmr
    G->>B: webhook (signed)
    B-->>G: 202
    B->>G: read PR, files, snapshots
    B->>B: plan, investigate, verify
    B->>G: COMMENT review when PUBLISH=true
```

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Deliveries show `401` | `WEBHOOK_SECRET` differs from the app's secret |
| `queued` but no review | Logs for `HTTPStatusError`: app not installed on the repo, or missing permission |
| Review says patch-only | `REPO_TOOLS=true` and Contents read permission |
| Agent errors | Model key and `REVIEW_MODEL` match |
