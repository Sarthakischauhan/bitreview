# Garmrr on Render Free

**Trial architecture** • GitHub sends signed events to a Cloudflare Worker. A Cloudflare Queue wakes the same Worker as a consumer. It sends a separately signed job to one Render Free web service. garmrr runs the Symphony agent in that same process. A SQLite-backed Durable Object coordinates each PR. Each pull request gets one Fly Sprite. It clones the pinned commits from GitHub itself, then serves the file tools and runs tests. No local tunnel, Fly Machine deployment or paid database is needed.

## Cost estimate

| Resource | Trial assumption | Estimated cost |
| --- | --- | --- |
| Render web service | Free plan, one instance, within workspace allowances | $0 fixed |
| Cloudflare Worker, Queues and Durable Objects | Free plan, within daily quotas | $0 fixed |
| Fly.io Sprites | 100 sessions, 60 seconds each, averaging 1 CPU, 1 GB RAM and 1 GB hot storage | $0.10 before credits |
| GPT-5.4 mini | 100 reviews averaging 50k input and 3k output tokens across all stages | $5.10 |
| Example total | 100 reviews with one sandbox each | **$5.20** |

Illustrative prices in USD, excluding taxes, extra network traffic, cold storage, retries and unrelated workspace use. One push can start another review. Cost depends on all batches and stages combined. At 200k input and 10k output per review, 100 reviews cost $19.50 in model calls alone. Uncapped runs can exceed these examples. Check the provider dashboards and set spending alerts before opening the app to outside contributors.

Recalculate using input tokens × $0.75/million plus output tokens × $4.50/million. Sandbox rates are $0.0385/CPU-hour, $0.021875/GB-hour RAM and $0.000683/GB-hour hot disk. Render logs report stage usage and Sprite elapsed wall time. Use Fly metering for actual resource consumption. Every review starts one Sprite, however many batches it has. Recalculate using the full workspace lifetime and number of batches.

[Render Free](https://render.com/docs/free) · [Queue pricing](https://developers.cloudflare.com/queues/platform/pricing/) · [Fly Sprites rates](https://fly.io/sprites/) · [Model rates](https://developers.openai.com/api/docs/models/gpt-5.4-mini)

## 1. Prepare credentials

Keep the GitHub App private, so only your own account can install it. The **Advanced** page of the app settings shows and changes this. Install it on one trusted repository first. Save the old webhook URL privately. Confirm the GitHub App has pull requests read/write, contents and issues read, and subscriptions to pull requests, issue comments and pull request review comments. The existing app webhook secret stays with GitHub and Cloudflare. Generate a separate 32-byte shared secret for Cloudflare and Render with `openssl rand -hex 32`. Keep it in a password manager.

Use a dedicated Fly organization on Sprites 2. Install the current flyctl, log in and create a token limited to the disposable Sprite name prefix. Check billing and credits before testing.

```sh
fly auth login
fly tokens create sprites --org YOUR_ORG --name garmrr --name-prefix garmrr-
```

Put the token in `.env` as `SPRITES_TOKEN`, then test the sandbox before deploying anything else. This clones a public repository, checks the network block, reports whether Fly's connector gateway is reachable, runs a long script, overwrites the code as root and confirms the checkpoint restores it. It uses no GitHub App or model key.

```sh
uv run garmrr sandbox-check
```

The Fly Free plan allows three Sprites in total, so keep `REVIEW_WORKERS=1`.

## 2. Create the Cloudflare resources, then deploy Render

From the checkout root, run these once with Node 22 or newer. Skip queue creation for queues that already exist. Keep the old webhook active until the signed smoke test succeeds.

```sh
npx wrangler@4 login
npx wrangler@4 queues create garmrr-reviews
npx wrangler@4 queues create garmrr-failed
npx wrangler@4 deploy --config edge/render.jsonc
npx wrangler@4 secret put QUEUE_SECRET --config edge/render.jsonc
```

The deployment registers the ReviewOwner SQLite migration. Copy the HTTPS workers.dev origin. The Worker cannot accept webhook traffic until the remaining secrets are set.


In [Render](https://dashboard.render.com/) create a Blueprint from Sarthakischauhan/garmrr. Select branch `main`. Use the root `render.yaml`. Confirm the preview shows one Free Docker web service with no disk and no paid resources. Leave automatic deploys off during the trial.

Supply these secret environment variables through the dashboard. Nothing secret belongs in Git.

| Render variable | Source |
| --- | --- |
| COORDINATOR_URL | Worker HTTPS origin only, without /lease |
| APP_ID | Numeric GitHub App ID |
| INSTALLATION_ID | Installations allowed to use this host, comma separated. It is the number at the end of the URL when you open the installed app under GitHub Settings, Applications, Configure. Startup fails if empty. Use `*` only if strangers may spend your credits |
| APP_PRIVATE_KEY | Entire multiline app.pem including its header and footer, with real newlines |
| QUEUE_SECRET | New random value from step 1 |
| SPRITES_TOKEN | Prefix-limited Fly token |
| OPENAI_API_KEY | For [Vercel AI Gateway](../SETUP.md#vercel-ai-gateway), replace this key in render.yaml with AI_GATEWAY_API_KEY. Include both for mixed routing. |

The Blueprint uses garmrr[bot], one job worker and PUBLISH=false. Use the deployed origin shown by Render. Wait for readiness before connecting GitHub.

```sh
export ORIGIN=https://YOUR-SERVICE.onrender.com
curl -fsS "$ORIGIN/readyz"
for route in jobs review answer runs webhook; do
  curl -s -X POST -o /dev/null -w "$route %{http_code}\n" "$ORIGIN/$route"
done
```

Expect readiness 200, unsigned /jobs 401 and the remaining POSTs 404. The public app exposes no generic model endpoint. The app key and model key share one process. Commands are sent only to the Sprite. Do not put credentials in tracked source files. The Sprite fetches the base and head commits from GitHub with a token limited to reading that one repository. The token is sent as a file, deleted after the clone and revoked before any PR code runs. Network access is limited to github.com during the clone and blocked afterwards. Excluded files are fetched, then deleted with the Git objects. Do not use path exclusions to enforce confidentiality.

## 3. Finish Worker configuration

Use the Render origin for BACKEND_URL without /jobs.

```sh
npx wrangler@4 secret put BACKEND_URL --config edge/render.jsonc
npx wrangler@4 secret put WEBHOOK_SECRET --config edge/render.jsonc
```

Use the same QUEUE_SECRET as Render and the same WEBHOOK_SECRET as the GitHub App. Confirm the queue consumer and dead-letter queue in the dashboard. Check that an unsigned POST to the Worker /webhook returns 401. Use the workers.dev URL printed during deployment.

## 4. Cut over and verify

1. Stop the old local receiver. Set the GitHub App webhook to `https://YOUR-WORKER.workers.dev/webhook` with SSL verification enabled. A signed ping returns 204.
2. Open a non-draft PR with a simple regression. Expect 202 in GitHub, a queue delivery and a finished dry run in the Render logs. Dry runs use model credits. Each finding appears in the logs as a `dry run finding` line. No GitHub comment should appear.
3. Use a change that a short test can catch, so the agent has a reason to call `prove`. Check Render logs for matching creating/deleted Sprite names and check Fly usage. A patch-only fallback or a review with no proofs does not validate sandbox execution. A Sprite can reach only github.com while cloning and nothing afterwards. On failure, inspect Fly and remove any orphaned garmrr- Sprite. Never run an untrusted PR on the host.
4. Wait until the queue drains. Set PUBLISH=true in Render, apply and wait for readiness. Keep the Blueprint in sync before a future resync. Comment `/garmrr full` on the test PR. Check that one review appears against the current commit, then redeliver the event to check deduplication. Check another event after 15 minutes of inactivity to test waking.
5. To stop, deactivate the GitHub webhook, pause queue consumption and set PUBLISH=false. Drain or discard pending jobs deliberately before reactivating. Review Fly resources and revoke unused credentials.

## Failure behavior and limits

The Worker checks GitHub's HMAC before queuing routing metadata. The consumer signs the compact envelope with a fresh timestamp. Render checks that signature and a five-minute freshness window before touching SQLite. A 202 with a matching pending receipt schedules a fresh poll in 60 seconds before acknowledging the current message. After 23 hours polls use the normal retry budget. Only a 200 with a matching completion receipt ends polling successfully. Three failed attempts stop new claims for that delivery. A run that dies without reporting counts as one when its lease is reclaimed, including Render restarts. Subsequent polls consume the queue retry budget. A loading page cannot acknowledge a review. Repeated failures go to garmrr-failed after 60 retries. Monitor both queues, especially for reviews lasting over an hour. Cloudflare Free retention is 24 hours and the allowance is 10,000 standard operations per day. Polls and retries use quota.

Render Free sleeps after idle time and can restart unexpectedly. Local SQLite can disappear. Posted reviews carry a hidden marker with the commit and command they cover, so redeliveries, old commands, help replies and incremental reviews all continue correctly from GitHub alone. Dry runs post nothing, so a redelivery after a restart repeats model work. A crash between posting and recording is recovered from the marker. Inspect failed jobs and GitHub deliveries before retrying. This trial trades durability for zero fixed hosting cost. The verifier deletes a Sprite on exit or lifetime expiry. garmrr also deletes expired timestamped Garmrr Sprites at startup and every minute while awake. While Render is down, cleanup waits for restart. For independent recovery run `python -m garmrr.adapters.sandbox.sprites` with SPRITES_TOKEN from a separate scheduler. Inspect older names without timestamps manually. Verify the network policy and deletion on a trusted fixture before enabling sensitive repositories. No shell runs directly on Render.

## Coordination and isolation

With COORDINATOR_URL set, Cloudflare Queues is the only pending job queue. Render calls the Worker’s signed /lease endpoint to acquire a 90-second lease per installation, repository and PR. The current generation renews every 20 seconds and before publication, and retries brief coordinator outages while its lease is still safe. Automatic PR jobs skip obsolete heads and cancel on a changed head. Completion receipts last seven days. A lease check and a GitHub POST cannot form one transaction, so keep marker reconciliation enabled.

The agent dispatches repository calls to a Python 3 guest through the Fly API. A fresh workspace lasts up to sandbox.workspace_seconds. PR code can use sudo in the Sprite, so nothing it touched is trusted. A checkpoint saved right after the clone is restored before the next file read. Shell output still comes from PR code, so it never counts as evidence alone. If a workspace stops early the review says findings may be missing. No package downloads, credentials or Linear tools are provided. Private context must stay out of public review sessions. Treat all guest output as untrusted. The publisher masks its own credentials and common secret formats, shows mentions and URLs as code, escapes HTML, then still posts the finding. It cannot detect every disclosure. Test the network policy with synthetic data before allowing private repositories.

To run without Cloudflare, leave COORDINATOR_URL unset. The original snapshot and optional sandbox backends remain available.
