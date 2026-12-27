# exile-ci

Правила работы с проектом — [Рабочие правила ExileForge](https://github.com/Sperance/ktor-bestgame/blob/HEAD/WORKFLOW.md).

CI и выкладка игры ExileForge. Код клиента и сервера лежит в закрытых репозиториях; здесь - только workflow, скрипты сборки и
публикации и выпуски клиента (Releases: APK, `update.json` с подписью - их читает игра).

- `.github/workflows/` - `client.yml` (проверки, сборки, релиз и выкладка в Google Play и RuStore), `server.yml` (проверки, образ и
  деплой сервера), `release.yml` (ручной запуск нужного режима), `vps.yml` (обслуживание сервера, копии базы, зеркало кода),
  `maintenance.yml` (состояние магазинов, чистка хранилища, еженедельный скан уязвимостей сервера, проверка секретов), `pages.yml` (страницы политики для магазинов),
  `telegram.yml` (пост о новой версии в группу Telegram), `telegram-important.yml` (пост в тему «Важное»).
- `ci/` - скрипты шагов. Журналы и артефакты публичны, поэтому всё, что раскрывает код или данные, шифруется (age, `ci/crypt.sh`),
  а в журнал попадает только итог шага (`ci/quiet.sh`). Секретов в репозитории нет - только ссылки на секреты GitHub.

Работа идёт в ветке `main`, черновики - в `wip` (на нём workflow не запускаются).

По команде владельца `Release window` сокращает выдержку магазинов со 168 до 24 часов, когда текущая сборка уже раздаётся целиком во всех каналах.
Прогон без `apply` проверяет слепок на изолированной копии боевого образа. С `apply` CI публикует две проверенные правки через перенос баланса.
Фактическое переключение делает сервер своим обычным циклом проверки каналов.

Анонс в «Обновлениях» и связанное «Важное» выходят после подтверждённого деплоя, статуса `ACTIVE` или `PUBLISHED` той же версии в RuStore и появления выпуска в публичной истории сайта. В модерации анонс ждёт в очереди `Maintenance → store-status`. Ручной запуск проверяет те же условия.

Перед переключением очереди Telegram дождитесь завершения старых задач, которые ещё могут отправить анонс. Продвигайте регистрацию версии, Maintenance и Telegram вместе. Старый запуск без явного режима пропускается. Автоматическая отправка доступна версиям с `telegram-announcement.json` в опубликованном выпуске. Workflow редактирует сообщение после сверки сохранённого подтверждения версии, сообщения и темы. Если привязка потерялась, исправьте существующий пост вручную в Telegram после подтверждения публикации.

### QA after a minor release

After a successful minor release, compare the published QA manifest with the new major and minor version. If QA is behind, run the normal client push workflow for the release commit. Recheck the manifest before reusing an unchanged build. Use the existing QA allocator, signing and test deployment checks. A patch release does not trigger this follow-up.

## Scheduled backup recovery

The scheduled job retries once after 300 seconds on a transport timeout, disconnect or a temporarily unavailable database. Before retrying it checks health and skips the duplicate if a valid daily archive appeared after the attempt started. A second failure records a backup incident. Keep the incident open until a newer checked archive exists. Permanent errors return immediately. Manual backup and restore stay under their existing controls.
