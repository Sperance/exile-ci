#!/usr/bin/env bash
# UI-тесты (сборка без R8) и строгий смоук R8 на запущенном эмуляторе (job `emulator` в client.yml); вывод - через ci/quiet.sh.
# В текущем каталоге: ui-apks/ (APK UI-тестов без R8; их же берёт StoreShotsTest) и каталоги строгой R8-сборки (ci/build-tasks.env); SHOTS=true - картинки магазина (StoreShotsTest).
set -euo pipefail

# Пути строгой R8-сборки - в ci/build-tasks.env
. "$(dirname "$0")/build-tasks.env"

adb install -r ui-apks/app.apk
adb install -r ui-apks/app-androidTest.apk
# Картинки магазина - только по запуску с shots: пуш и релиз их не делают
# ReleaseSmokeTest идёт только на строгой R8-сборке ниже
if [[ ${SHOTS:-false} == true ]]; then skip=com.sperance.exileforge.ui.ReleaseSmokeTest; else skip=com.sperance.exileforge.ui.ReleaseSmokeTest,com.sperance.exileforge.ui.StoreShotsTest; fi
only=(-e notClass "$skip")
adb shell am instrument -w "${only[@]}" com.sperance.exileforge.test/androidx.test.runner.AndroidJUnitRunner | tee ui-results.txt
python3 -c "import pathlib,re; text=pathlib.Path('ui-results.txt').read_text(); assert re.search(r'OK \([1-9]\d* tests?\)', text) and not re.search(r'FAILURES!!!|INSTRUMENTATION_FAILED|INSTRUMENTATION_ABORTED', text), text"
[[ ${SHOTS:-false} != true ]] || adb pull /sdcard/Android/data/com.sperance.exileforge/files/design design-preview
# Сборка UI-тестов и строгая R8 - разные APK одного пакета: ставим начисто
adb uninstall com.sperance.exileforge.test
adb uninstall com.sperance.exileforge
adb install -r "$MINIFIED_APK"
adb install -r "$MINIFIED_TEST_APK"
adb shell am instrument -w -e class com.sperance.exileforge.ui.ReleaseSmokeTest com.sperance.exileforge.test/androidx.test.runner.AndroidJUnitRunner | tee release-smoke.txt
python3 -c "import pathlib,re; text=pathlib.Path('release-smoke.txt').read_text(); assert re.search(r'OK \([1-9]\d* tests?\)', text) and not re.search(r'FAILURES!!!|INSTRUMENTATION_FAILED|INSTRUMENTATION_ABORTED', text), text"
