# Garmrr in three hours

**Finish line** • One real GitHub PR gets one COMMENT review on its current commit while your local launcher and tunnel are stopped. A redelivery produces zero additional reviews. Leave publishing off if the dry run fails.

Use one Fly.io Machine in San Jose, one persistent SQLite volume and the existing Garmrr GitHub App. Send the signed webhook directly to Fly. Symphony stays on loopback. Skip Cloudflare, E2B and tracing tonight. This is a single-host rollout with downtime during replacements. Fly hosting and model usage are billable. Check the Fly estimate and set a provider spending limit before accepting external PRs.

## 0:00–0:25 • Prepare the checkout and credentials

Use the existing checkout containing your ignored `.env` and `app.pem`. Fetch the branch first if PR 7 is still open. Use updated main after merge.

```sh
git fetch origin
git switch review/uncapped
git pull --ff-only origin review/uncapped
brew install flyctl uv ripgrep node
fly auth login
fly auth whoami
uv sync --locked --all-extras
chmod 600 .env app.pem
uv run --locked --all-extras garmrr doctor
```

Use Python 3.12+ and npm. Confirm the branch contains `src/garmrr/runs.yaml`. Check the existing app ID, bot login, model, provider key and matching webhook secret of at least 20 characters. The signing key belongs in app.pem. Keep both files outside Git. Doctor checks local configuration, not live provider access.

In [the app settings](https://github.com/settings/apps/garmrr), record the old webhook URL and current installation scope privately for rollback. Confirm pull requests read/write, contents and issues read, plus pull request, issue comment and pull request review comment events. Prefer one test repository for initial rollout. An installation ID can cover multiple repositories. A webhook URL change affects every installation.

## 0:25–0:50 • Choose budgets and test

The shipped [runs.yaml](../src/garmrr/runs.yaml) leaves per-stage turns, tool calls, tokens and runtime unlimited. `null` clears an inherited nullable budget. `plan`, `investigate` and `verify` are separate Symphony sessions. `ask` covers patch-only passes and thread answers. Parallel investigators each receive the configured budget. A per-stage budget is not a monthly spend cap.

To set optional limits, edit the bundled YAML before building. For example, these sections bound runtime except during verification.

```yaml
defaults:
  max_runtime_seconds: 600
stages:
  verify:
    max_runtime_seconds: null
    max_tool_calls: 100
```

For local overrides set `GARMRR_RUN_CONFIG` to a trusted file available to both services. The Fly image uses the bundled file. Local paths are not uploaded. Restart after editing, or rebuild for Fly. `REVIEW_SPECIALISTS` overrides YAML when set. Local demo fixtures use simulated GitHub and model responses.

```sh
uv run --locked --all-extras python -m unittest -q
./local.sh
```

Expect a signed webhook 202 and a review 200. Check the combined Docker smoke test under GitHub Actions. If CI is unavailable, use the remote build and readiness checks below before changing the webhook.

## 0:50–1:30 • Provision once and deploy

Pick a unique public app name and your billing organization. Run the two create commands only for a new deployment. For an existing app first check `fly status -a "$APP"` and `fly volumes list -a "$APP"`. Never attach another app's secrets or create a second volume to bypass a failed deploy.

```sh
export APP="garmrr-$(openssl rand -hex 5)"
echo "$APP"
fly apps create "$APP"
fly volumes create garmrr_data --region sjc --size 1 -a "$APP"
uv run --locked --all-extras python deploy/stage_secrets.py
fly secrets list -a "$APP"
fly deploy --remote-only --ha=false -a "$APP"
fly status -a "$APP"
fly checks list -a "$APP"
curl -fsS "https://$APP.fly.dev/readyz"
```

Save APP for future terminals. The helper stages the app identity, key, webhook secret, selected models and corresponding provider keys, optional installation filter and PUBLISH=false. It uses stdin for values. Rerunning it returns the next deployment to dry-run mode. Do not use it on a live app without planning that change.

Expect one running Machine and successful readiness. The check verifies job consumers and Symphony. It does not call GitHub or the model. The SQLite database lives on /data. Snapshots are disposable on /snapshots. Review jobs use one worker by default on Fly. Monitor disk and memory, particularly on large repositories. Allow additional time if account verification, billing or regional capacity blocks provisioning.

## 1:30–2:05 • Cut over in dry-run mode

Stop the local launcher and tunnel once Fly is ready. In GitHub App settings set the active webhook URL to the output of the first command, keep the existing secret and enable SSL verification. Use a second terminal with the same APP value for logs.

```sh
echo "https://$APP.fly.dev/webhook"
fly logs -a "$APP"
```

Open a small non-draft PR with an obvious, harmless regression in a test repository. Check GitHub Recent Deliveries for 202. Look for queued work, stage IDs, the correct commit and a completed dry_run. Confirm zero GitHub comments. Inspect stored run summaries if needed.

```sh
fly ssh console -a "$APP" -C '/app/.venv/bin/garmrr logs'
```

Stop here for a signature failure, missing run, unexpected repository, provider failure or unexplained fallback to patch-only review. A 202 only confirms receipt. A 401 usually means the secrets differ. Check installation scope and app permissions for GitHub errors. For a 503 inspect Fly logs and both processes.

## 2:05–2:35 • Enable publishing on the test PR

```sh
fly secrets set PUBLISH=true -a "$APP"
fly checks list -a "$APP"
curl -fsS "https://$APP.fly.dev/readyz"
```

After the restart, post `/garmrr full` as an owner or collaborator. Verify the bot posted one COMMENT review against the current head. Confirm the expected regression appears inline. Redeliver that same event in GitHub and verify no duplicate review. Push a fix and confirm a new run on the new SHA. Check for stale or repeated comments.

## 2:35–3:00 • Expand or roll back

Expand the installation only after the smoke test passes. For all installed repositories, remove a temporary INSTALLATION_ID filter if you set one. Recheck readiness after any secret change. Confirm the machine stays online with the Mac offline. Keep the old webhook URL and monitor the first few real PRs. Failed webhook deliveries during downtime may need manual redelivery.

To halt new writes, deactivate the webhook and switch to dry-run mode. An in-flight write may already have reached GitHub.

```sh
fly secrets set PUBLISH=false -a "$APP"
fly checks list -a "$APP"
```

For local recovery restart the local launcher and tunnel, restore the working tunnel URL plus /webhook, and reactivate deliveries. A restarted quick tunnel may have a new URL. Keep the Fly volume. Turning publishing off does not stop hosting or model charges. Review costs and deprovision separately if abandoning Fly.

### References

[Fly app creation](https://fly.io/docs/flyctl/apps-create/) · [Volumes](https://fly.io/docs/flyctl/volumes-create/) · [Secrets via stdin](https://fly.io/docs/flyctl/secrets-set/) · [Deployment flags](https://fly.io/docs/flyctl/deploy/) · [GitHub App webhooks](https://docs.github.com/en/rest/apps/webhooks)
