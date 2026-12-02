# ExileForge CI agent instructions

At the start of each session, read the live [ExileForge workflow rules](https://github.com/Sperance/ktor-bestgame/blob/HEAD/WORKFLOW.md) from the server repository’s default branch. Use it for workflow decisions across the client, server, CI and skills.

Read the applicable [CI rules](CLAUDE.md) before changing this repository. This English navigation guide does not replace them. Use the server revision pinned by the client to resolve shared rules.

## Start and branch discipline

- Workflows run from `main`. Use the shared `wip` and the default branch. Use detached worktrees for separate tasks.
- Check origin working and draft refs for client, server, and CI; verify the client's `backend` pin. Follow the documented shallow-history refresh procedure without displacing local or unpushed work. Promote only approved, checked work by fast-forward in the order CI → server → client.
- Only Maintenance → `branches` deletes integrated drafts; do not use `git push --delete`. Keep session work, mockups and handoffs out of Git in `.tmp/work/` per the [shared release flow](https://github.com/Sperance/ktor-bestgame/blob/HEAD/agent-rules/release.md). Do not commit old `audit/work/` material.

## Validate without releasing

- This repository, its Actions output, and its artifacts are public. Keep private code, data and credentials out of them; use `ci/quiet.sh` and the established age-encryption path.
- Use the project Gradle cache offline. The precheck requires at least 4 GB `MemAvailable`, one Gradle run at a time, `-Xmx4g` and `--max-workers=1`; CI jobs run on Ubuntu 24.04. Run `ci/precheck.sh` for CI changes and never bypass hooks. A docs-only reuse exception applies only when the existing detectors recognize the full diff.
- Before promotion require green Check wip on the exact client/server pair. It can build and automatically deploy to **test**; do not invoke it as a read-only test. An identical checked candidate reuses its image without a new test build. Surface status-read failures and flag runtime over 1.4× the median. Fix the cause across affected repositories, then add a guard or regression check.
- `client-push` and `server-push` validate without release. An explicit release instruction from the owner authorizes the executor to run Production Release and verify publication. For `client`, require the code-relevant server head pinned in the client and the checked image. The owner selects `bump=patch|minor`; CI sets versions. Keep `server` / `server-rebuild` separate. R8/emulator gates apply to release or screenshots, not routine pushes or Check wip.
- Telegram announcements for client releases, including release-linked Important posts, require the confirmed production deployment, the matching RuStore build in `ACTIVE` or `PUBLISHED`, and the matching entry in the public update history. `Maintenance → store-status` checks pending announcements. Apply the same rule to manual workflows.

## References

- [CI rule source at the reviewed commit](https://github.com/Sperance/exile-ci/blob/031d8d66f055f7d506fd8a01ea6c8b112bb5e69e/CLAUDE.md)
- [Shared release process](https://github.com/Sperance/ktor-bestgame/blob/8b3b8fd5dde7029eb44d4fde710b3e29ad8523c0/rules-md/common/process/versions-release.md)
- [Server CI](https://github.com/Sperance/ktor-bestgame/blob/8b3b8fd5dde7029eb44d4fde710b3e29ad8523c0/rules-md/server/ci.md) · [VPS maintenance](https://github.com/Sperance/ktor-bestgame/blob/8b3b8fd5dde7029eb44d4fde710b3e29ad8523c0/rules-md/server/vps-maintenance.md)
- Use the authorized CI workflow for VPS maintenance. Where unsupported, present the owner separate command blocks with expected output, verification, and rollback.
- This is a translation aid, not approval to record a new rule, create a branch, or release.
