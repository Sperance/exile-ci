#!/usr/bin/env bash
# Старый клиент проверяет пару «свой клиент + свой сервер» (ревизия сервера должна совпасть, окно правил - тоже),
# а job `compat` гоняет его против нового сервера с чистой базой: там своё окно ревизий и своя эпоха правил,
# поэтому сверку окна и отпечатка мира ослабляем - их проверяет сторож выката по живому окну.
# Остальное (разбор контента старой моделью, вход, герой, провод) проверяется как есть.
# Патч не применился - красный: иначе проверка совместимости прошла бы молча, ни о чём не сказав.
set -euo pipefail
file=${1:-core/src/test/kotlin/com/sperance/exileforge/core/ServerIntegrationTest.kt}
if [ ! -f "$file" ]; then
    echo "::notice::the oldest client has no contract test at $file: the compat check has nothing to run"
    exit 0
fi
patched=0
revision='assertEquals\(API_REVISION, (manifest|[[:alnum:]_]+\.[[:alnum:]_]+\.[[:alnum:]_]+\([[:alnum:]_]+ = true\))\.revision\)'
if grep -Eq "$revision" "$file"; then
    sed -i -E "s#$revision#assertTrue(\\1.revision >= API_REVISION, \"the server revision is below the client\")#g" "$file"
    patched=1
fi
if grep -Eq 'assertEquals\([[:space:]]*API_REVISION[[:space:]]*,' "$file"; then
    echo "::error::unhandled API revision assertion in the oldest client contract"
    exit 1
fi
if grep -q 'manifest.requireWorkbench()' "$file"; then
    sed -i 's/manifest.requireWorkbench()/Unit/' "$file"
    patched=1
fi
if grep -q 'assertEquals(TestContent.index.hash, index.hash,' "$file"; then
    sed -i 's#assertEquals(TestContent.index.hash, index.hash, .*#assertTrue(index.hash.isNotEmpty(), "the served content has no fingerprint")#' "$file"
    patched=1
fi
if grep -q 'assertEquals(manifest.content.hash, index.hash,' "$file"; then
    sed -i 's#assertEquals(manifest.content.hash, index.hash, .*#assertTrue(index.hash.isNotEmpty(), "the world of the server has no fingerprint")#' "$file"
    patched=1
fi
if grep -q 'an unchanged hero should answer 304' "$file"; then
    # Пустой ответ на второй просмотр законен: отметка чтения героя считается правилами, закреплёнными за клиентом, и пока она совпадает
    # с серверной, неизменившийся герой отвечает 304. Непустой ответ тоже законен: у клиента старее отметка (в ней нет новых полей снимка),
    # и сервер присылает снимок заново. Патч принимает оба, но непустой ответ обязан сохранить все части героя.
    sed -i 's#assertEquals(null, api.hero.view(heroId, parts), "an unchanged hero should answer 304")#assertTrue(api.hero.view(heroId, parts)?.let { parts.merge(it).complete } ?: true, "the second view kept every part")#' "$file"
    patched=1
fi
if [ "$patched" = 0 ]; then
    echo "::error::the contract test of the oldest client changed: the compat patch must be updated"
    exit 1
fi
echo "compat patch: the revision equality, the window, the world fingerprint and the empty answer of the hero are relaxed"
