"""Decide whether a pull request needs a review, before spending anything on one."""

from contextlib import nullcontext
from dataclasses import replace
from functools import partial

from garmrr.adapters import coordinator, tracing
from garmrr.adapters.github.auth import GitHubError, allowed, clone_token, installation_client
from garmrr.adapters.github.content import load_config
from garmrr.adapters.github.pull_request import PullRequest, mine
from garmrr.models import presentation
from garmrr.models.commands import TRUSTED, accepted, commands, focus, helped, review_markers
from garmrr.repositories.reviews import Reviews
from garmrr.services import overview, review, threads
from garmrr.settings import Settings

EYES, DONE = "eyes", "hooray"  # GitHub has eight reactions and none is a check mark.


async def handle(db, job, transport=None):
    """Do one job from the queue."""
    installation, repo, number, kind = job
    if not allowed(installation):
        return
    publish, store = Settings.load().publish, Reviews(db)
    with installation_client(installation, transport) as api:
        pull = PullRequest(api, repo, number)
        pr = pull.fetch()
        lease = coordinator.active.get()
        if lease and lease.sha:
            if lease.sha != pr["head"]["sha"]:
                return
            if kind == "review":
                lease.current = partial(pull.is_current, lease.sha)
        if kind == "review":
            await process(pull, store, pr, publish, token=partial(clone_token, installation, repo, transport))
            return
        if kind == "chat":
            await threads.answer(pull, store, pr, publish, pull.diff_comments())
        if publish:
            try:
                await overview.recount(pull, pr)
            except (GitHubError, RuntimeError) as error:
                if kind == "recount":
                    raise
                # A reply can only settle a finding, never reopen one, and the answer is already posted.
                print(pull.path, "not recounted after a reply", type(error).__name__, flush=True)


async def process(pull, store, pr, publish, token=nullcontext):
    """Review this commit unless something says not to, and show on the commands where that stands."""
    reviews = await own_reviews(pull, pr["head"]["sha"]) if publish else []
    if pr["draft"]:
        return
    comments = pull.conversation()
    said = comments + replies(pull)
    orders = accepted(said)
    if publish:
        acknowledge(pull, orders)
    outdated = await consider(pull, store, pr, publish, token, reviews, comments, said)
    if publish and not outdated:
        finish(pull, orders)


async def consider(pull, store, pr, publish, token, reviews, comments, said):
    """Return whether the pull request changed during the review, so nothing was posted and the next one has to answer."""
    request, full, paused, helps = commands(said)
    # GitHub is the durable record. The local database can vanish when a host restarts.
    markers, shown = [], None
    if publish:
        ours = mine(comments)
        help_reply(pull, store, set(helps) - helped(bodies(ours)))
        # A review that never finished leaves only its notice. The next one takes that comment over.
        shown = overview.latest(ours)
        # Reviews from before the overview had its own comment carry markers too.
        markers = review_markers(bodies([*reviews, *([shown] if shown else [])]))
    target = review.Target(pull, store, pr, publish, token, request, reviews, shown)
    if store.is_done(target.key):
        return
    config = load_config(pull.api, pull.root, target.base)
    served = store.is_done(target.run_id) or request in {r for _, r in markers}
    fresh = request and not served
    if (paused or not config.get("automatic", True)) and not fresh:
        return
    # Anyone can open a pull request on a public repository, but only the team decides to spend on it.
    if pr.get("author_association") not in TRUSTED and not fresh:
        print(pull.path, "not reviewed: the author is outside the team. A collaborator can comment /garmrr", flush=True)
        return
    if (target.sha, request) in markers:
        store.mark_done(target.key)
        return
    if fresh:
        target = replace(target, focus=next(focus(c["body"]) for c in accepted(said) if c["id"] == request))
    with store.run(pull.path, target.sha) as record, tracing.span(
        "garmrr.pull_request", "chain", **tracing.pull_request(pull, pr, publish), review_id=record["id"]
    ) as observation:
        tracing.annotate(observation, input={
            "pull_request": f"{pull.repo}#{pull.number}", "sha": target.sha, "title": pr.get("title"), "publish": publish})
        await review.run(target, config, record, since=markers[-1][0] if markers else None, full=fresh and full)
        tracing.annotate(observation, output={
            k: record.get(k) for k in ("status", "published", "verdict", "event", "labels", "comments")})
    return record["status"] == "stale"


async def own_reviews(pull, sha):
    """garmrr's earlier reviews. An approval covers one commit, so older ones are taken back
    before anything can stop the next review."""
    await coordinator.guard()
    reviews = mine(pull.reviews())
    old = [r for r in reviews if r.get("state") == "APPROVED" and r.get("commit_id") != sha]
    pull.withdraw(old, "New commits arrived after this approval.")
    # Keep them in the history, which says what was already reviewed.
    return [dict(r, state="DISMISSED") if r in old else r for r in reviews]


def replies(pull):
    """Comments on the diff, which may hold commands too. A review can go ahead without them."""
    try:
        return pull.diff_comments()
    except GitHubError as error:
        print(pull.path, "replies not read", type(error).__name__, flush=True)
        return []


def acknowledge(pull, orders):
    """Prick up our ears at the newest command. GitHub has no dog among its reactions."""
    if not orders or reacted(orders[-1], EYES) or reacted(orders[-1], DONE):
        return
    try:
        pull.react(orders[-1], EYES)
    except GitHubError as error:  # Only a courtesy, so the review goes on.
        print(pull.path, "command not acknowledged", type(error).__name__, flush=True)


def finish(pull, orders):
    """Swap our eyes for the done reaction, also on older commands that this review answered."""
    try:
        for order in orders:
            # The newest one may have got its eyes after we read it.
            if not reacted(order, EYES) and (order is not orders[-1] or reacted(order, DONE)):
                continue
            for eyes in [r for r in mine(pull.reactions(order)) if r["content"] == EYES]:
                pull.react(order, DONE)  # First, so a crash in between leaves both and a retry cleans up.
                pull.unreact(order, eyes)
    except GitHubError as error:  # Only a courtesy, the review is already posted.
        print(pull.path, "command not marked as done", type(error).__name__, flush=True)


def reacted(comment, content):
    return (comment.get("reactions") or {}).get(content)


def help_reply(pull, store, helps):
    if pending := store.unhelped(sorted(helps)):
        pull.comment("".join(f"<!-- garmrr-help:{i} -->\n" for i in pending) + presentation.HELP)
        store.mark_helped(pending)


def bodies(items):
    return [item.get("body") or "" for item in items]
