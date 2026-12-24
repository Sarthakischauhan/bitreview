# Setup

For the hosted free-tier trial follow [Render, Cloudflare and Fly Sprites](docs/render.md). The Docker and Fly Machine steps below are separate alternatives.

## Start locally

Install Python 3.12+, uv, ripgrep and npm. From the checkout run `./local.sh`. The demo starts workerd and garmrr, sends a signed fixture, prints the captured review and exits. GitHub and model calls are simulated.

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

The local launcher reads `.env` and keeps `reviews.sqlite3` in the checkout. It has no queue. To run the same pieces as production, use Docker (step 3b).

## Test each part locally

Install the command once. It includes the Symphony harness. Run it from the folder that holds `.env` and `app.pem`.

```sh
uv tool install '.[sprites,tracing]'
garmrr review https://github.com/owner/name/pull/7
```

That reviews the pull request in one process, with no server, queue or webhook, and prints the findings. Add `--publish` to post them, `--sandbox docker` or `--sandbox sprites` to choose where tests run, or `--model openai:gpt-5.4-mini`. The app must be installed on the repository. Do not use `--publish` while a running garmrr is reviewing the same pull request, or both may post.

| Part | Command |
| --- | --- |
| Settings | `garmrr doctor` |
| Review and harness | `garmrr review <PR link>` |
| Fly Sprites | `garmrr sandbox-check` |
| Langfuse | `garmrr trace-check` |
| Worker and queue logic | `node --test edge/queue.test.mjs` |
| Webhook, without keys | `./local.sh` |
| Edge, queue, garmrr and Sprites together | `docker compose up -d --build --wait edge garmrr`, then `garmrr send <PR link>` |

`send` signs the event GitHub would send, so it needs no tunnel and no change to the app. The containers post only with `PUBLISH=true`. A commit that was already reviewed is skipped. `./local.sh` and the containers both use port 8787, so stop one before starting the other.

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

Edit [runs.yaml](src/garmrr/runs.yaml) or set `GARMRR_RUN_CONFIG` to a trusted YAML file. Restart after editing. Keep keys in `.env`. Set both provider and model together. For example, to spend more reasoning on reviews, edit the existing defaults and stages.

```yaml
defaults:
  provider: openai
  model: gpt-5.4-mini
  reasoning_effort: low
stages:
  review: {reasoning_effort: high}
  answer: {provider: anthropic, model: claude-sonnet-5-5, reasoning_effort: null}
```

This example needs both keys. Omit a stage field to inherit its default. Use `null` to leave effort to the provider. Symphony receives the selected effort directly, so choose a level your model supports. Model precedence is stage environment variable (e.g. `REVIEW_MODEL_REVIEW`), stage YAML, `REVIEW_MODEL`, then YAML defaults. Environment model values use `provider:model`.

After `./local.sh`, run a real patch-only review with `.venv/bin/garmrr review --local --base origin/main`. The agent sees only the diff and nothing is posted. To let it read the repository, use `./local.sh --real` with `REPO_TOOLS=true` and your GitHub App settings. Set `EXECUTION_BACKEND=docker` to let it run tests in disposable containers, or keep the read-only snapshot default.

| Model | Key |
| --- | --- |
| `openai:gpt-5.4-mini` (default) | `OPENAI_API_KEY` |
| `anthropic:claude-sonnet-5-5` | `ANTHROPIC_API_KEY` |
| `vercel:openai/gpt-5.4-mini` | `AI_GATEWAY_API_KEY` |

### Vercel AI Gateway

Set `AI_GATEWAY_API_KEY` in .env. Symphony also accepts `VERCEL_AI_GATEWAY_API_KEY`. For gateway-only reviews, remove any direct `REVIEW_MODEL` or stage overrides and edit the existing defaults in runs.yaml.

```yaml
defaults:
  provider: vercel
  model: openai/gpt-5.4-mini
  reasoning_effort: medium
```

Use the gateway's vendor/model ID. For just one stage, set `REVIEW_MODEL_REVIEW=vercel:openai/gpt-5.4-mini`. Only stages using direct providers need their respective keys.

## 3a. Run on Fly.io (always on)

Follow the [three-hour rollout](docs/tonight.md) to stage secrets, deploy one persistent machine and test before publishing.

## 3b. Run on your machine with Docker

This runs the hosted setup on one machine. Only the sandboxes run elsewhere, on Fly.

| Container | Stands in for | What it does |
| --- | --- | --- |
| `edge` | Cloudflare | The same Worker, Queue and Durable Object, in Cloudflare's local runtime |
| `garmrr` | Render | Runs reviews and creates a Fly Sprite for each PR |
| `tunnel` | A public address | Gives GitHub a temporary HTTPS URL that reaches `edge` |

1. Save the app key as `app.pem` in this folder and copy `.env.example` to `.env`.
2. Fill in `APP_ID`, `BOT_LOGIN`, `INSTALLATION_ID`, `WEBHOOK_SECRET`, `QUEUE_SECRET`, `SPRITES_TOKEN` and your model key. Create the Fly token as described in [step 1 of the hosted guide](docs/render.md#1-prepare-credentials).
3. Build the images and test the sandbox on Fly:

```sh
docker compose build
docker compose run --rm --no-deps garmrr garmrr sandbox-check
```

4. Start everything and find the public address:

```sh
docker compose up -d
docker compose logs tunnel | grep trycloudflare.com
```

Your webhook URL is that address plus `/webhook`. It changes whenever the tunnel restarts, so update the app each time. Follow a review with `docker compose logs -f garmrr`, and stop with `docker compose down`.

The queue lives in memory, so events still waiting are lost when `edge` restarts. Comment `/garmrr` to run them again. Leases and finished events are kept in a volume. Do not run this and the Render setup for the same GitHub App at once, because the app has only one webhook URL.

## 4. Connect the webhook

In the app settings set **Webhook URL** to the address from step 3 and save. Under **Advanced**, the ping delivery should show `204` with Docker and `202` with Fly.io.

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
    B->>B: review with tools
    B->>G: COMMENT review when PUBLISH=true
```

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Deliveries show `401` | `WEBHOOK_SECRET` differs from the app's secret |
| `queued` but no review | Logs for `HTTPStatusError`: app not installed on the repo, or missing permission |
| Review says patch-only | `REPO_TOOLS=true` and Contents read permission |
| Agent errors | Model key and `REVIEW_MODEL` match |
