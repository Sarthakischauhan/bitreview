#!/usr/bin/env python3
"""Follow garmrr's review of one pull request and exit when the verdict on its newest commit is in.

Usage: watch.py [number | link | branch]     Default: the pull request of the current branch.
Prints one line per event, then the verdict with every open bug.
Exit code: 0 all clear, 1 something to act on, 2 no review to wait for.
Needs Python 3.9 and a signed-in GitHub CLI (gh). It only reads.
"""

import argparse
import json
import re
import subprocess
import sys
import time

QUERY = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    state isDraft headRefOid
    commits(last: 1) { nodes { commit { committedDate } } }
    comments(last: 100) { nodes { databaseId body url createdAt authorAssociation author { login } } }
    reviews(last: 50) { nodes { state author { login } commit { oid } } }
    reviewThreads(last: 100) { nodes { isResolved path line comments(first: 1) { nodes { body url author { login } } } } }
  } } }"""
COMMANDS = ("/garmrr", "/garmr", "@garmrr", "@garmrr[bot]")
NOT_REVIEWS = ("pause", "sit", "resume", "walk", "help", "speak")
TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")
DONE = re.compile(r"<!-- garmrr:([0-9a-f]+):(\d+) -->")
RUNNING = re.compile(r"<!-- garmrr-started -->.*?reviewing `([0-9a-f]+)`.*?<!-- /garmrr-started -->", re.S)
CLEAR = "All clear, safe to merge"


def gh(*args):
    done = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or "gh failed")
    return json.loads(done.stdout)


def readable(body):
    text = re.sub(r"<!--.*?-->|<img[^>]*>|</?(?:kbd|sub|details|summary)>", "", body, flags=re.S)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def requested(comments):
    """The newest comment that asks for a review."""
    found = {"databaseId": 0, "createdAt": ""}
    for comment in comments:
        words = [word.lower().strip(".,!?:") for word in comment["body"].split()[:2]]
        if words and words[0] in COMMANDS and words[1:] not in [[word] for word in NOT_REVIEWS] \
                and comment["authorAssociation"] in TRUSTED:
            found = comment
    return found


def look(pr, bot="garmrr"):
    """What garmrr has said so far: the open bugs and, once there is nothing left to wait for, an exit code and a text."""
    def own(item):
        return ((item.get("author") or {}).get("login") or "").replace("[bot]", "") == bot

    head, comments = pr["headRefOid"], pr["comments"]["nodes"]
    bugs = {}
    for thread in pr["reviewThreads"]["nodes"]:
        first = thread["comments"]["nodes"][0]
        if own(first) and not thread["isResolved"]:
            bugs[first["url"]] = f"{thread['path']}:{thread['line'] or '?'}", readable(first["body"])
    seen = dict(head=head, bugs=bugs, running=False, code=None, text="")
    if pr["state"] != "OPEN":
        return dict(seen, code=2, text=f"The pull request is {pr['state'].lower()}.")
    if pr["isDraft"]:
        return dict(seen, code=2, text="This is a draft. garmrr reviews it once it is marked ready: gh pr ready")

    asked = requested(comments)
    since = max(asked["createdAt"], pr["commits"]["nodes"][0]["commit"]["committedDate"])
    for comment in filter(own, comments):
        body = comment["body"]
        if "<!-- garmrr-failed:" in body and "finish this review" in body and comment["createdAt"] > since:
            return dict(seen, code=2, text=readable(body))
        if running := RUNNING.search(body):
            seen["running"] = seen["running"] or head.startswith(running[1])
        elif (done := DONE.search(body)) and head == done[1] and int(done[2]) >= asked["databaseId"]:
            approved = any(own(r) and r["state"] == "APPROVED" and r["commit"]["oid"] == head for r in pr["reviews"]["nodes"])
            clear = CLEAR in body and not bugs
            seen.update(code=0 if clear else 1, text="\n\n".join(filter(None, (
                readable(body), approved and "Approved on GitHub.", comment["url"]))))
    return seen


def say(text):
    print(f"garmrr: {text}", flush=True)


def watch(owner, name, number, bot, minutes, every):
    started, told, errors, head, waiting = time.monotonic(), set(), 0, None, True
    while time.monotonic() - started < minutes * 60:
        try:
            pr = gh("api", "graphql", "-f", "query=" + QUERY, "-f", "owner=" + owner, "-f", "name=" + name,
                    "-F", f"number={number}")["data"]["repository"]["pullRequest"]
            errors = 0
        except (RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
            errors += 1
            if errors == 5:
                say(f"cannot read the pull request: {error}")
                return 2
            time.sleep(every)
            continue
        seen = look(pr, bot)
        if seen["head"] != head:
            head = seen["head"]
            say(f"watching {owner}/{name}#{number} at {head[:7]}")
            told.discard("running")
        if seen["running"] and "running" not in told:
            told.add("running")
            say(f"started reviewing {head[:7]}")
        for url, (where, body) in seen["bugs"].items():
            if url not in told:
                told.add(url)
                say(f"open bug in {where}: {body.partition(chr(10))[0].strip('*')} {url}")
        if seen["code"] is not None:
            print(f"\n{seen['text']}", flush=True)
            for url, (where, body) in seen["bugs"].items():
                print(f"\n--- {where} {url}\n{body}", flush=True)
            return seen["code"]
        if waiting and "running" not in told and time.monotonic() - started > 300:
            waiting = False
            say("no review after 5 minutes. It may be queued, paused, only run on command, or not be installed here")
        time.sleep(every)
    say(f"no verdict after {minutes:g} minutes")
    return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pull_request", nargs="?", help="number, link or branch")
    parser.add_argument("--bot", default="garmrr", help="name of the GitHub App, if yours is not garmrr")
    parser.add_argument("--minutes", type=float, default=45, help="give up after this long")
    parser.add_argument("--every", type=float, default=15, help="seconds between checks")
    args = parser.parse_args()
    try:
        url = gh("pr", "view", *filter(None, [args.pull_request]), "--json", "url")["url"]
    except (RuntimeError, OSError) as error:
        say(f"no pull request found: {error}")
        return 2
    owner, name, _, number = url.split("/")[-4:]
    return watch(owner, name, int(number), args.bot, args.minutes, args.every)


if __name__ == "__main__":
    sys.exit(main())
