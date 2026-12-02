#!/usr/bin/env bash
# Самопроверка exile-ci: правки .github/** и ci/** проходят её перед пушем в wip, тот же набор идёт workflow selfcheck.yml на пуше в main.
# Секретов и сети не нужно (20-30 с). Шаги:
#   syntax   YAML каждого файла .github/**.yml разбирается, каждый блок run проходит `bash -n` (ci/check-syntax.py; нужен модуль yaml)
#   shell    `bash -n` каждого ci/**.sh и shellcheck (уровень error), если он есть на машине
#   python   компиляция (синтаксис) каждого ci/**.py
#   unittests самопроверка ci/test_notes.py (выжимка «Что нового» магазинов), ci/test_history.py (коммит номера версии - не игровое изменение),
#            ci/test_guard_permissions.py (права вызывающего и вызываемого workflow), python -m unittest
#   guards   сторожа публичного репозитория: ci/guard-network.py (голая сеть вне retry.sh и net.py), ci/guard-parity.py (карта «шаг CI -> шаг precheck»),
#            ci/guard-test-vps.py (тестовый стенд без боевых ключей), ci/guard-releases.py (служебный релиз только предрелизом), ci/guard-test-version.py (формат версии теста x.y.z_test),
#            ci/guard-dispatch.py (запуск workflow только через ci/dispatch-wait.sh, у запускаемого вход caller в run-name),
#            ci/guard-age.py (каждая зовущаяся утилита age ставится ensure_age), ci/guard-paths.py (путь к файлу этого репозитория считается от рабочего каталога шага и не ведёт наружу),
#            ci/guard-permissions.py (вызываемый workflow не просит прав на запись, которых не даёт вызывающий; запускаемый workflow берёт права из своего файла),
#            ci/guard-gradle-repos.py (зеркало Maven Central в pluginManagement обоих корней Gradle и правил раньше портала Gradle),
#            ci/guard-cache-writers.py (job, которая зовёт gradlew, обязана брать кэш Gradle писателем: читатель после вытеснения записи зависимостей остаётся холодным навсегда),
#            ci/guard-status-contract.py (текст статуса «check-wip», который пишет CI, подходит под шаблон хука pre-push приватных репозиториев),
#            ci/guard-step-outputs.py (значение steps.X.outputs.Y берётся только из шага с id: X своей же задачи - иначе оно пустое и workflow зелёный),
#            ci/guard-step-self-ref.py (условие шага читает только те шаги своей задачи, что уже выполнялись: своё или позднее - значение пустое, шаг не идёт)
# В конце печатается таблица времён шагов; любой упавший шаг даёт код 1, остальные шаги всё равно идут.
set -uo pipefail

cd "$(dirname "$0")/.."

failed=0
timings=()

step() {
    local name=$1 started=$SECONDS
    shift
    echo "== $name"
    if "$@"; then
        timings+=("$name $((SECONDS - started))s")
    else
        timings+=("$name $((SECONDS - started))s-FAILED")
        failed=1
    fi
}

shell_syntax() {
    local code=0 file
    while IFS= read -r file; do
        bash -n "$file" || { echo "::error file=$file::bash -n failed"; code=1; }
    done < <(find ci -name '*.sh' | sort)
    return "$code"
}

shell_lint() {
    if ! command -v shellcheck >/dev/null 2>&1; then
        echo "shellcheck is not installed here: skipped (the selfcheck workflow runs it)"
        return 0
    fi
    find ci -name '*.sh' -print0 | sort -z | xargs -0 shellcheck -S error
}

python_compile() {
    find ci -name '*.py' -print0 | sort -z | xargs -0 python3 -I -c '
import sys
bad = 0
for path in sys.argv[1:]:
    try:
        compile(open(path, encoding="utf-8").read(), path, "exec")
    except SyntaxError as error:
        print(f"::error file={path}::{error.msg} (line {error.lineno})")
        bad = 1
sys.exit(bad)
'
}

guards() {
    local code=0
    python3 -I ci/guard-network.py || code=1
    python3 -I ci/guard-test-vps.py || code=1
    python3 -I ci/guard-releases.py || code=1
    python3 -I ci/guard-dispatch.py || code=1
    python3 -I ci/guard-age.py || code=1
    python3 -I ci/guard-paths.py || code=1
    python3 -I ci/guard-permissions.py || code=1
    python3 -I ci/guard-cache-writers.py || code=1
    python3 -I ci/guard-schedule.py || code=1
    python3 -I ci/guard-step-outputs.py || code=1
    python3 -I ci/guard-step-self-ref.py || code=1
    # Сторожа с файлами репозиториев: в check-wip идут копии файлов из клонов, локально - сами локальные клоны.
    # Без них (нет EXILE_CLIENT/EXILE_SERVER) эти проверки пропускаются: их файлов на машине нет.
    if [ -n "${EXILE_CLIENT:-}" ] && [ -n "${EXILE_SERVER:-}" ]; then
        python3 -I ci/guard-parity.py --client-precheck "$EXILE_CLIENT/scripts/precheck.sh" --server-precheck "$EXILE_SERVER/scripts/precheck.sh" || code=1
        python3 -I ci/guard-test-version.py --update-sh "$EXILE_SERVER/deploy/update.sh" || code=1
        python3 -I ci/guard-edge.py --snippet "$EXILE_SERVER/deploy/test/Caddyfile.snippet" --install "$EXILE_SERVER/deploy/test/install.sh" || code=1
        python3 -I ci/guard-gradle-repos.py --server "$EXILE_SERVER/settings.gradle.kts" --server-rules "$EXILE_SERVER/rules/settings.gradle.kts" --client "$EXILE_CLIENT/settings.gradle.kts" || code=1
        python3 -I ci/docs-only.py parity "$EXILE_SERVER/scripts/docs-only.sh" || code=1
        python3 -I ci/guard-status-contract.py --hook "$EXILE_SERVER/.githooks/pre-push" || code=1
    else
        python3 -I ci/guard-parity.py || code=1
        python3 -I ci/guard-test-version.py || code=1
        python3 -I ci/guard-edge.py || code=1
        echo "   EXILE_CLIENT/EXILE_SERVER не заданы: сторожа с файлами репозиториев (паритет с precheck, формат теста, edge, список документов) пропущены"
    fi
    return "$code"
}

netcall_errors() {
    local said
    said=$(bash -c 'set -euo pipefail; . ci/retry.sh; netcall once bash -c "echo refused >&2; exit 1"' 2>&1) && return 1
    [[ $said == *refused* ]] || { echo "netcall under set -e drops the error text of a failed call" >&2; return 1; }
}

python3 -c 'import yaml' 2>/dev/null || { echo "precheck: python3 needs the yaml module (pip install pyyaml)" >&2; exit 2; }

step syntax python3 -I ci/check-syntax.py
step shell-syntax shell_syntax
step shell-lint shell_lint
step python python_compile
step unittests python3 -I -m unittest discover -s ci -p "test_*.py"
step guards guards
step netcall netcall_errors

echo "== timings"
total=0
for row in "${timings[@]}"; do
    printf '   %-16s %s\n' "${row% *}" "${row##* }"
    seconds=${row##* }
    [[ $seconds =~ ^([0-9]+)s$ ]] && total=$((total + BASH_REMATCH[1]))
done
printf '   %-16s %ss\n' total "$total"

if ((failed)); then
    echo "precheck: RED" >&2
    exit 1
fi
echo "precheck: green"
