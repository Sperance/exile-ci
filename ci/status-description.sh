#!/usr/bin/env bash
# Описание статуса «check-wip»: его пишет job record (ci/check-wip-status.sh) и читает хук pre-push приватных репозиториев
# (.githooks/pre-push: «Check wip success (…)»). Один источник текста: и запись статуса, и сторож контракта
# (ci/guard-status-contract.py) берут его отсюда, поэтому текст CI и шаблон хука не расходятся.
# Использование: status-description.sh <success|failure> <client|server> <полный sha другого репозитория> -> текст в stdout.
set -euo pipefail

state=${1:?}
counterpart=${2:?}
sha=${3:?}

[[ $state == success || $state == failure ]] || { echo "status-description.sh: состояние success или failure" >&2; exit 2; }
[[ $counterpart == client || $counterpart == server ]] || { echo "status-description.sh: второй аргумент client или server" >&2; exit 2; }
[[ $sha =~ ^[0-9a-f]{40}$ ]] || { echo "status-description.sh: третий аргумент - полный sha" >&2; exit 2; }

if [ "$state" = success ]; then
  echo "Check wip success ($counterpart $sha)"
else
  echo "Check wip failed ($counterpart $sha)"
fi
