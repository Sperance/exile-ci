# ExileForge CI

Read the live [ExileForge workflow](https://github.com/Sperance/ktor-bestgame/blob/HEAD/WORKFLOW.md) at the start of each session. It defines branches, checks, promotion, release, and [Telegram](https://github.com/Sperance/ktor-bestgame/blob/HEAD/agent-rules/telegram.md). Read game contracts at the client-pinned server revision.

- The working branch is `main`. Use `ci/precheck.sh` for changes to this repository and check self-validation after promotion. Workflows use Ubuntu 24.04. Surface failures reading commit status and warn when a run exceeds 1.4× its median.
- Check wip writes exact client/server commit statuses with `CHECK_WIP_TOKEN` or `EXILEFORGE_TOKEN` and requires Commit statuses write access to both repositories. The test deployment has its own conclusion. Follow [QA verification](https://github.com/Sperance/ktor-bestgame/blob/HEAD/agent-rules/reports.md#after-a-test-deployment).
- This repository and its Actions outputs are public. Keep private source, player data, and credentials out of logs and artifacts. Use `ci/quiet.sh` and the existing age encryption flow with `LOG_AGE_RECIPIENT`.
- Follow [server CI](https://github.com/Sperance/ktor-bestgame/blob/HEAD/rules-md/server/ci.md) and [VPS maintenance](https://github.com/Sperance/ktor-bestgame/blob/HEAD/rules-md/server/vps-maintenance.md). Use authorized workflows. For an unsupported operation, provide the owner the exact commands, expected output, verification, and rollback. Follow the project branch hook.

- Android device checks run only in GitHub Actions. Check wip forwards require_android_ui for mandatory exact-pair coverage; missing/failed/skipped required emulator proof blocks both commit status and QA. No local emulator, KVM, adb, APKSim or preliminary duplicate UI run.
