# AGENTS.md

## Промты для задач с БД
- БД (SQLite): C:\MyPhytonProjects\roller_bot\roller_school.db (DATABASE_URL из config.py).
- Указывайте путь к БД/файлу, формат вывода (консоль/файл), кодировку (utf-8).
- Критерий «старой схемы»: WorkoutRegistration.final_result_json IS NULL.
- Запуск скриптов с `$env:PYTHONIOENCODING='utf-8'`.
