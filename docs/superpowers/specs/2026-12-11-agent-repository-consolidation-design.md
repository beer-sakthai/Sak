# Agent Repository Consolidation Design

## Intent

Create one reviewable integration branch from canonical `Sak` that preserves
the current CircleCI smarter-testing edits and selectively incorporates the
agent-skills consolidation, CircleCI deployment, and Claude instruction work
held in the sibling workspaces.

## Goals

- Use canonical `Sak` as the base and leave the user's existing checkout unchanged.
- Preserve the current uncommitted smarter-testing changes.
- Integrate the complete agent-skills consolidation from `Sak-agents-p12`; do not
  duplicate the smaller `Sak-agents-unify` subset.
- Bring in the CircleCI deployment work and Claude instruction cleanup only after
  reviewing their overlaps and security-sensitive behavior.
- Finish with a coherent branch, passing applicable tests and static checks.

## Non-goals and anti-goals

- Do not delete, reset, or rewrite any source workspace.
- Do not push, merge into a shared branch, publish images, or change credentials.
- Do not blindly combine all files from every clone.
- Do not integrate generated caches or build logs.

## Constraints

- The canonical source checkout is `Sak`; integration happens in the isolated
  `Sak-consolidation` worktree.
- Existing dirty files are evidence to preserve, not disposable noise.
- `Sak-agents-p12` supersedes `Sak-agents-unify` because it contains the latter's
  skills-inventory work plus the broader consolidation history.
- Deployment workflow changes must retain pinned image/dependency behavior and
  must not expose secrets in logs or shell arguments.

## Approaches considered

1. Selective integration: preserve each source workspace, apply only the useful
   commits and diffs into the isolated canonical branch, and verify after each
   group. Chosen because it keeps provenance and limits conflicts.
2. Merge every branch wholesale: rejected because the branches contain overlapping
   and uncommitted work with different purposes.
3. Keep the clones separate: rejected because it leaves the agent capabilities
   and operational changes fragmented.

## Selected approach

Use selective integration in five reviewable tasks: preserve canonical dirty
changes, integrate the complete p12 agent consolidation, integrate CircleCI
deployment changes, integrate Claude instruction changes, then run a whole-branch
verification and security review. Any conflict is resolved in favor of the
canonical behavior unless the source change is demonstrably additive and tested.
