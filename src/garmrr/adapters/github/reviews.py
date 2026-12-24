"""Reviews, review threads and labels on GitHub.

GitHub keeps a bot's approval or block until the bot replaces or dismisses it, so old ones are withdrawn here.
"""

import httpx

THREADS = """query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    reviewThreads(first: 50, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes { isResolved resolvedBy { login } path line
        finding: comments(first: 1) { nodes {
          author { login __typename } body
          reactions(content: THUMBS_DOWN, first: 50) { nodes { user { login } } }
        } }
        replies: comments(last: 100) { nodes { authorAssociation body } }
      }
    }
  } }
}"""


def review_threads(api, repo, number):
    owner, name = repo.split("/")
    after = None
    while True:
        variables = dict(owner=owner, name=name, number=int(number), after=after)
        response = api.post("/graphql", json={"query": THREADS, "variables": variables}).raise_for_status().json()
        if response.get("errors"):
            raise ValueError("GraphQL error")
        page = response["data"]["repository"]["pullRequest"]["reviewThreads"]
        yield from page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]


def can_write(api, root, login):
    response = api.get(f"{root}/collaborators/{login}/permission")
    return response.is_success and response.json().get("permission") in ("admin", "write")


STATES = {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED"}


def save_overview(api, path, existing, body):
    """Edit the one overview comment of a pull request, or write it the first time."""
    root, number = path.rsplit("/pulls/", 1)
    if existing:
        api.patch(f"{root}/issues/comments/{existing}", json={"body": body}).raise_for_status()
    else:
        api.post(f"{root}/issues/{number}/comments", json={"body": body}).raise_for_status()


def post(api, path, review, old):
    """Post new findings and the approval or block. The overview has a comment of its own.

    A review without either would only repeat the overview, so it is left out.
    Comments on a whole file have their own endpoint. They go first, so a retry after a crash sees them.
    An approval or block replaces old reviews, a comment does not, so then they are withdrawn before it.

    GitHub refuses some approvals, such as on the app's own pull request. The findings still matter.
    """
    for comment in (c for c in review["comments"] if c.get("subject_type") == "file"):
        api.post(path + "/comments", json=dict(comment, commit_id=review["commit_id"])).raise_for_status()
    review = dict(review, comments=[c for c in review["comments"] if c.get("subject_type") != "file"])
    if review["event"] == "COMMENT":
        withdraw(api, path, old, "Replaced by a newer review.")
    if not review["comments"] and (
        review["event"] == "COMMENT" or STATES[review["event"]] in {r["state"] for r in old}
    ):
        return review["event"]
    response = api.post(path + "/reviews", json=review)
    if response.status_code == 422 and review["event"] != "COMMENT":
        print(path, "GitHub refused", review["event"], "so posting a comment instead", flush=True)
        return post(api, path, dict(review, event="COMMENT"), old)
    response.raise_for_status()
    return review["event"]


def withdraw(api, path, reviews, reason):
    """Dismiss garmrr's own earlier approvals and blocks.

    A block that stays is only a nuisance. An approval that stays is not safe, so fail and let the job retry.
    """
    for review in reviews:
        try:
            api.put(f"{path}/reviews/{review['id']}/dismissals", json={"message": reason}).raise_for_status()
        except httpx.HTTPError as error:
            print(path, "could not withdraw", review["state"], type(error).__name__, flush=True)
            if review["state"] == "APPROVED":
                raise


def apply_labels(api, path, names):
    """Add labels last. A review that is already posted must not fail over them."""
    root, number = path.rsplit("/pulls/", 1)
    try:
        api.post(f"{root}/issues/{number}/labels", json={"labels": names}).raise_for_status()
        return names
    except httpx.HTTPError as error:
        print(path, "labels not added", type(error).__name__, flush=True)
        return []
