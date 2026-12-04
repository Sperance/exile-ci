#!/usr/bin/env bash
# Запуск другого workflow этого репозитория и ожидание его итога: единственное место, где CI зовёт `gh workflow run` (сторож ci/guard-dispatch.py).
# Запуск без ожидания («выстрелил и забыл») прятал красные прогоны: вызывающий заканчивался зелёным, а запущенный падал, и никто не замечал.
# Использование: bash ci/dispatch-wait.sh <workflow.yml> <ref> [-f ключ=значение ...]
# Как работает:
#   1. к входам добавляется `caller=<GITHUB_RUN_ID>-<GITHUB_RUN_ATTEMPT>-<случайное>`; запущенный workflow объявляет вход `caller` и несёт его в `run-name`
#      (display_title прогона), так прогон находится однозначно, даже если рядом идут другие запуски того же workflow;
#   2. запуск - `retry.sh once` (повторяется только когда запрос заведомо не дошёл). Берём ID из ответа GitHub CLI.
#      Для старого CLI без ответа ищем метку в display_title (до 60 попыток с паузой 10 с);
#   3. Опрос карточки прогона ждёт его итог. Список задач появляется позже карточки, поэтому читаем его только после неуспеха.
# DISPATCH_WAIT_SOFT=1 - красный запущенный прогон только предупреждение (::warning:: со ссылкой), код 0: для постов в Telegram и прочего, что выпуск не держит.
# Окружение: GH_TOKEN (право actions: write и read), GITHUB_REPOSITORY, GITHUB_RUN_ID, GITHUB_RUN_ATTEMPT. Журнал публичен: в него идут только имя workflow,
# номер и ссылка прогона и имена упавших job'ов.
# Взаимные ожидания (тупик): вызывающий job держит свою concurrency-группу, пока ждёт; запущенный прогон не должен ждать ту же группу или вызывающий прогон.
# Каждая пара проверена и описана в шапке workflow, что зовёт этот файл.
set -euo pipefail

here=$(dirname "${BASH_SOURCE[0]}")
. "$here/retry.sh"

workflow=${1:?usage: dispatch-wait.sh <workflow.yml> <ref> [-f key=value ...]}
ref=${2:?usage: dispatch-wait.sh <workflow.yml> <ref> [-f key=value ...]}
shift 2

repo=$GITHUB_REPOSITORY
caller="${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:-1}-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
soft=${DISPATCH_WAIT_SOFT:-0}

summary() {
    [[ -z ${GITHUB_STEP_SUMMARY:-} ]] || echo "$1" >> "$GITHUB_STEP_SUMMARY"
}

dispatch=$(netcall once gh workflow run "$workflow" -R "$repo" --ref "$ref" -f caller="$caller" "$@")
run_prefix="${GITHUB_SERVER_URL%/}/$repo/actions/runs/"
id=${dispatch#"$run_prefix"}
if [[ ! $id =~ ^[0-9]+$ || $dispatch == "$id" ]]; then
    id=""
    for attempt in $(seq 1 60); do
        id=$(netcall read gh api "repos/$repo/actions/workflows/$workflow/runs?event=workflow_dispatch&per_page=50" \
            --jq ".workflow_runs[] | select(.display_title | contains(\"$caller\")) | .id" | head -1 || true)
        [[ -z $id ]] || break
        echo "run of $workflow with $caller is not listed yet (attempt $attempt of 60)"
        sleep 10
    done
fi
[[ -n $id ]] || { echo "::error::$workflow was dispatched, but its run was not found in 10 minutes: does its run-name carry inputs.caller?"; exit 1; }

url="$run_prefix$id"
echo "waiting for $workflow run $url"
summary "- $workflow: [run $id]($url)"

wait_for_run() {
    local status errors missed=0
    errors=$(mktemp)
    while true; do
        if status=$(netcall read gh api "repos/$repo/actions/runs/$id" \
            --jq 'if .status == "completed" then (.conclusion // "unknown") else "" end' 2>"$errors"); then
            missed=0
            if [[ -n $status ]]; then
                rm -f "$errors"
                echo "$status"
                return
            fi
        elif [[ $missed -lt 12 ]] && grep -q 'HTTP 404' "$errors"; then
            missed=$((missed + 1))
        else
            cat "$errors" >&2
            rm -f "$errors"
            return 1
        fi
        sleep 15
    done
}

conclusion=$(wait_for_run) || conclusion=unknown
if [[ $conclusion == success ]]; then
    echo "$workflow run $url: success"
    summary "  - $conclusion"
    exit 0
fi
failed=$(netcall read gh api "repos/$repo/actions/runs/$id/jobs?per_page=100" --jq '[.jobs[] | select(.conclusion == "failure" or .conclusion == "cancelled") | .name] | join(", ")' || true)
summary "  - $conclusion${failed:+ ($failed)}"
if [[ $soft == 1 ]]; then
    echo "::warning::$workflow run $url finished with $conclusion${failed:+ ($failed)}: the caller goes on"
    exit 0
fi
echo "::error::$workflow run $url failed ($conclusion${failed:+: $failed})"
exit 1
