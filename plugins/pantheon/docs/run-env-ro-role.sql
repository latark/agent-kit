-- Роль Postgres только с SELECT для `pantheon outside run --env` (metis-1287, решение владельца 20.11, В1 — А).
--
-- Как поставить
--  1. Скопировать этот файл в миграции проекта (supabase/migrations/<время>_pantheon_ro.sql) и заменить public.example
--     на таблицы, которые читает скрипт: на каждую — свой grant и своя политика. Не `all tables`: новая таблица с
--     личными данными не должна открыться сама. Дальше — обычный PR проекта и обычное применение миграции.
--     Пароля в миграции нет, и роль создаётся без права входа: до шага 2 подключиться ею нельзя.
--  2. Владелец в своём терминале, вне Claude Code (роли пароль не видят):
--       openssl rand -hex 32                          -- пароль; короче 24 знаков список не примет
--       psql "<строка подключения владельца базы>"
--         \password pantheon_ro                       -- скрытый ввод, в журнал базы уходит только хеш
--         alter role pantheon_ro login;
--  3. Проверить (запросы внизу файла), затем в том же терминале:
--       pantheon outside run-allow key OWNER/REPO ИМЯ -- скрытый ввод строки вида
--         postgresql://pantheon_ro:<пароль>@<host>:5432/postgres?sslmode=require
--         (у пулера Supabase имя роли — pantheon_ro.<проект>)
--       pantheon outside run-allow add ФАЙЛ.toml      -- запись списка: script, args, keys, hosts
--  Отозвать: alter role pantheon_ro nologin; сменить пароль — снова шаг 2 и run-allow key.

create role pantheon_ro nologin noinherit nosuperuser nocreatedb nocreaterole noreplication connection limit 3;
-- Второй слой, не граница: сессия может снять его сама. Граница — ниже: у роли нет ни одного права, кроме select
alter role pantheon_ro set default_transaction_read_only = on;
alter role pantheon_ro set statement_timeout = '60s';

grant usage on schema public to pantheon_ro;

grant select on public.example to pantheon_ro;
-- Таблица с RLS без политики отдала бы ноль строк. Лишние строки или колонки не нужны — сузить using (…) и
-- перечислить колонки: grant select (id, status) on public.example
create policy pantheon_ro_select on public.example for select to pantheon_ro using (true);

-- Проверка после шага 2 — от владельца базы. Каждый запрос должен вернуть пусто; строка — это путь записи или чтения
-- мимо списка: права сняты с PUBLIC (revoke … from public) либо функция переписана, и только потом кладётся ключ.
--
-- а) Права на таблицы, кроме select:
--   select c.oid::regclass, p.priv from pg_class c
--     cross join unnest(array['INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p(priv)
--     join pg_namespace n on n.oid = c.relnamespace
--    where c.relkind in ('r','p','v','m','f') and n.nspname not in ('pg_catalog','information_schema')
--      and has_schema_privilege('pantheon_ro', n.oid, 'USAGE') and has_table_privilege('pantheon_ro', c.oid, p.priv);
-- б) Функции SECURITY DEFINER, доступные роли, — работают с правами своего хозяина:
--   select p.oid::regprocedure from pg_proc p join pg_namespace n on n.oid = p.pronamespace
--    where p.prosecdef and n.nspname <> 'pg_catalog' and has_schema_privilege('pantheon_ro', n.oid, 'USAGE')
--      and has_function_privilege('pantheon_ro', p.oid, 'EXECUTE');
-- в) Роли, в которые можно перейти:
--   select r.rolname from pg_roles r where r.rolname <> 'pantheon_ro' and pg_has_role('pantheon_ro', r.oid, 'MEMBER');
-- г) Создание объектов в схемах:
--   select n.nspname from pg_namespace n where has_schema_privilege('pantheon_ro', n.oid, 'CREATE');
