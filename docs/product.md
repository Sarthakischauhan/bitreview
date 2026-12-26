# What Garmrr promises

Maintainers install Garmrr to catch regressions before merging a GitHub pull request.
Authors should be able to verify a finding from the review. We would rather miss a
possible bug than ask an author to undo a deliberate product decision.

## When a review should happen

- With automatic reviews disabled, pushing a commit should stay quiet. An explicit
  review command should still work. Check both paths before reporting a skipped review.
- GitHub may deliver an event twice and a worker may restart. A retry is expected.
  Posting a second copy of the same review because of a retry is a failure.

## What gets published

- A review can finish without findings. Style preferences and hypothetical features
  are out of scope. An intentional change can still lose data or break a caller.
- Approval and blocking are separate choices. A clean review alone does not grant
  permission to approve. A finding alone does not grant permission to block.
- The base branch sets review policy. A PR that disables blocking should still face
  the policy in force before it merges.

## How much work to do

The lead can finish without asking a helper or running a reproduction. Only claim
a reproduction when the check passes on clean base and fails on clean head.
A sandbox or time limit can leave a review incomplete. Preserve verified findings
and be honest about what was checked.
