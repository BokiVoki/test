set local lock_timeout = '3s';
set local statement_timeout = '20s';
do $$
declare before_rows bigint; before_sum numeric;
begin
  lock table public.todos in access exclusive mode;
  select count(*),sum(sort::numeric) into before_rows,before_sum from public.todos;
  if (select atttypid from pg_attribute where attrelid='public.todos'::regclass and attname='sort')='integer'::regtype then
    alter table public.todos alter column sort type bigint using sort::bigint;
  end if;
  if not exists (select 1 from pg_attribute where attrelid='public.todos'::regclass and attname='sort' and atttypid='bigint'::regtype)
    or before_rows <> (select count(*) from public.todos)
    or before_sum is distinct from (select sum(sort::numeric) from public.todos)
    then raise exception 'todos.sort verification failed'; end if;
end $$;
notify pgrst, 'reload schema';
