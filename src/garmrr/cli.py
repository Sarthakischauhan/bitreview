"""Operator commands for the Garmrr package."""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from importlib.util import find_spec
from pathlib import Path

from dotenv import load_dotenv

from garmrr.repositories.database import connect
from garmrr.repositories.reviews import Reviews
from garmrr.settings import STAGES, Settings, provider_key_name


def doctor():
    cfg = Settings.load()
    providers = {cfg.stage_model(stage, cfg.model).partition(":")[0].upper()
                 for stage in STAGES}
    secret = "QUEUE_SECRET" if os.getenv("COORDINATOR_URL") else "WEBHOOK_SECRET"
    required = ["APP_ID", "BOT_LOGIN", secret]
    required.extend(provider_key_name(provider, os.environ) for provider in sorted(providers))
    if cfg.backend == "sprites":
        required.append("SPRITES_TOKEN")
    missing = [name for name in required if not os.getenv(name)]
    if not os.getenv("APP_PRIVATE_KEY") and not Path(os.getenv("APP_PRIVATE_KEY_PATH", "app.pem")).is_file():
        missing.append("app.pem")
    for module, enabled in (
        ("core_harness", True),
        ("jwt", True),
        ("sprites", cfg.backend == "sprites"),
        ("opentelemetry", os.getenv("LANGFUSE_PUBLIC_KEY")),
    ):
        if enabled and not find_spec(module):
            missing.append(module)
    if missing:
        raise SystemExit("Missing: " + ", ".join(missing))
    from garmrr.adapters.github.auth import app_token

    try:
        app_token()
    except Exception:
        raise SystemExit("Invalid GitHub App signing configuration") from None
    with connect():  # Opening it creates or checks the schema.
        pass
    print("Local configuration OK. Credentials have not been sent to providers.")


def logs(follow):
    with connect() as db:
        seen = set()
        while True:
            for review_id, path, status, report in Reviews(db).finished_runs():
                if review_id in seen:
                    continue
                print(review_id, path, status, report, flush=True)
                seen.add(review_id)
            if not follow:
                return
            time.sleep(1)


async def local_review(base):
    from garmrr.agent import review
    from garmrr.services.batching import select

    def git(*args):
        return subprocess.check_output(["git", *args])

    ref = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode().strip()
    names = git("diff", "--name-only", "--no-renames", "-z", ref, "--").decode().split("\0")
    files = []
    for path in filter(None, names):
        patch = git(
            "--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv", "--no-renames", ref, "--", path
        ).decode(errors="replace")
        i = patch.find("\n@@ ")
        files.append({"filename": path, "patch": patch[i + 1 :] if i >= 0 else ""})
    batches, skipped, _ = select(files, {})
    results = [
        await review(Settings.load().model, {"title": "Local diff against " + ref}, batch)
        for batch in batches
    ]
    print(json.dumps({"reports": results, "skipped": skipped}, indent=2))


def main():
    parser = argparse.ArgumentParser(prog="garmrr")
    cmds = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "doctor", "serve", "eval"):
        cmds.add_parser(name, add_help=name != "eval")
    cmds.add_parser("dev").add_argument("--real", action="store_true")
    cmds.add_parser("logs").add_argument("--follow", action="store_true")
    cmds.add_parser("replay").add_argument("review_id")
    cmds.add_parser("trace-check")
    sending = cmds.add_parser("send")
    sending.add_argument("link")
    sending.add_argument("--url", default="http://127.0.0.1:8787/webhook")
    cmds.add_parser("sandbox-check").add_argument("--repo", default="Sarthakischauhan/garmrr")
    manual = cmds.add_parser("review")
    target = manual.add_mutually_exclusive_group(required=True)
    target.add_argument("link", nargs="?", help="review this pull request here and now")
    target.add_argument("--local", action="store_true")
    target.add_argument("--repo")
    manual.add_argument("--pr", type=int)
    manual.add_argument("--base", default="HEAD")
    manual.add_argument("--publish", action="store_true", help="with a link, post the review to GitHub")
    manual.add_argument("--sandbox", choices=("snapshot", "docker", "sprites"), help="with a link, where tests run")
    manual.add_argument("--model", help="with a link, such as openai:gpt-5.4-mini")
    args, rest = parser.parse_known_args()
    cmd = args.command
    if rest and cmd != "eval":
        parser.error("unexpected arguments: " + " ".join(rest))
    if cmd == "init":
        import secrets

        with open(".env", "x", opener=lambda p, f: os.open(p, f, 0o600)) as f:
            f.write(
                "BOT_LOGIN=garmrr[bot]\nAPP_ID=\nWEBHOOK_SECRET="
                + secrets.token_hex(32)
                + "\nQUEUE_SECRET="
                + secrets.token_hex(32)
                + "\nINSTALLATION_ID=\nSPRITES_TOKEN=\nOPENAI_API_KEY=\nAI_GATEWAY_API_KEY=\nPUBLISH=false\nREPO_TOOLS=true\n"
            )
        print("Created .env. Configure the same webhook secret in GitHub.")
        return
    if cmd == "dev":
        if not Path("edge/local.py").is_file():
            parser.error("Run dev from the Garmrr checkout")
        if not Path("edge/node_modules/.bin/workerd").is_file():
            subprocess.run(
                [
                    "npm",
                    "install",
                    "--prefix",
                    "edge",
                    "--no-save",
                    "--no-package-lock",
                    "workerd@1.20261216.1",
                ],
                check=True,
            )
        os.execv(sys.executable, [sys.executable, "edge/local.py"] + (["--real"] if args.real else []))
    if cmd in ("doctor", "review", "eval", "logs", "replay", "sandbox-check", "trace-check", "send"):
        load_dotenv(".env", interpolate=False)
    if Path("app.pem").is_file():
        os.environ.setdefault("APP_PRIVATE_KEY_PATH", "app.pem")
    if cmd == "doctor":
        doctor()
    elif cmd == "trace-check":
        from garmrr.adapters.tracing import check as trace_check

        if not trace_check():
            raise SystemExit("Langfuse did not accept the test trace. Check the LANGFUSE_ settings")
        print("Langfuse accepted a test trace named garmrr.check")
    elif cmd == "send":
        from garmrr.services.local import send

        if not os.getenv("WEBHOOK_SECRET"):
            parser.error("Set WEBHOOK_SECRET in .env")
        print("Queued", send(args.link, args.url), "- follow it with: docker compose logs -f garmrr")
    elif cmd == "sandbox-check":
        from importlib.resources import files

        from garmrr.services.sandbox_check import check

        if not os.getenv("SPRITES_TOKEN"):
            parser.error("Set SPRITES_TOKEN in .env")
        asyncio.run(check(args.repo, files("garmrr.agent.tools").joinpath("files.py").read_bytes()))
    elif cmd == "logs":
        logs(args.follow)
    elif cmd == "replay":
        with connect() as db:
            report = Reviews(db).report(args.review_id)
            if not report:
                parser.error("Unknown review ID")
            print(json.dumps(json.loads(report), indent=2))
    elif cmd == "eval":
        if not Path("evals/replay.py").is_file():
            parser.error("Run eval from the Garmrr checkout")
        os.execv(sys.executable, [sys.executable, "-m", "evals.replay", *rest])
    elif cmd == "review":
        if args.link:
            from garmrr.services.local import review as review_link

            report = asyncio.run(review_link(args.link, args.publish, args.sandbox, args.model))
            if report is None:
                raise SystemExit("Nothing to review. It is a draft, paused, from outside the team or already reviewed")
            print("Review", report["status"], "with", len(report.get("comments", ())), "findings")
        elif args.local:
            asyncio.run(local_review(args.base))
        else:
            import re

            from garmrr.repositories.jobs import enqueue

            installation = os.getenv("INSTALLATION_ID", "")
            if (
                not installation.isdigit()
                or not args.pr
                or args.pr < 1
                or not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo)
            ):
                parser.error("Set one INSTALLATION_ID and supply --repo owner/name --pr NUMBER")
            enqueue((int(installation), args.repo, args.pr, "review"))
            print("Queued for the running garmrr serve")
    else:
        import uvicorn

        uvicorn.run("garmrr.app:create_app", factory=True, host=os.getenv("HOST", "127.0.0.1"),
                    port=int(os.getenv("PORT", "8080")), access_log=False)
