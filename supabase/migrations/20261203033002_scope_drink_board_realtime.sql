-- Keep the existing board policy for other boards and enforce can_view for drink store topics.
create policy "drink board broadcasts require store view permission"
on realtime.messages
as restrictive
for select
to authenticated
using (
  (select realtime.topic()) !~ '^board:drink-refill(:|$)'
  or (
    (select realtime.topic()) ~ '^board:drink-refill:store:[0-9]+(:preview)?$'
    and exists (
      select 1
      from public.app_users u
      where u.id = (select auth.uid()) and u.is_active = true
        and (
          exists (select 1 from public.app_roles r where r.id = u.role_id and r.code in ('admin', 'leader'))
          or exists (
            select 1 from public.user_store_assignments a
            where a.user_id = u.id and a.can_view = true
              and a.store_id::text = split_part((select realtime.topic()), ':', 4)
          )
        )
    )
  )
);

create or replace function private.notify_board_change()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_new jsonb;
  v_old jsonb;
  v_board_id bigint;
  v_board_key text;
  v_revision bigint;
  v_actor uuid;
  v_new_store text;
  v_old_store text;
  v_topic text;
  v_payload jsonb;
begin
  if tg_op <> 'DELETE' then
    v_new := to_jsonb(new);
  end if;
  if tg_op <> 'INSERT' then
    v_old := to_jsonb(old);
  end if;

  v_board_id := coalesce(
    nullif(v_new ->> 'board_id', '')::bigint,
    nullif(v_old ->> 'board_id', '')::bigint
  );
  v_actor := coalesce(
    nullif(v_new ->> 'updated_by', '')::uuid,
    nullif(v_new ->> 'created_by', '')::uuid,
    nullif(v_new ->> 'deleted_by', '')::uuid,
    nullif(v_old ->> 'updated_by', '')::uuid
  );

  update public.shared_boards
  set revision = revision + 1,
      updated_at = now(),
      updated_by = coalesce(v_actor, updated_by)
  where id = v_board_id
  returning key, revision into v_board_key, v_revision;

  if v_board_key is null then
    return null;
  end if;
  v_topic := 'board:' || v_board_key;
  if v_board_key = 'drink-refill' then
    v_new_store := v_new ->> 'store_id';
    v_old_store := v_old ->> 'store_id';
    if coalesce(v_new_store, v_old_store) is null then
      return null;
    end if;
    if v_new_store is not null and v_old_store is not null and v_new_store <> v_old_store then
      v_payload := jsonb_build_object('boardKey', v_board_key, 'revision', v_revision);
      perform realtime.send(v_payload, 'changed', v_topic || ':store:' || v_old_store, true);
      perform realtime.send(v_payload, 'changed', v_topic || ':store:' || v_new_store, true);
      return null;
    end if;
    v_topic := v_topic || ':store:' || coalesce(v_new_store, v_old_store);
  end if;

  perform realtime.send(
    jsonb_build_object(
      'boardKey', v_board_key,
      'revision', v_revision,
      'table', tg_table_name,
      'operation', tg_op,
      'record', v_new,
      'oldRecord', v_old
    ),
    'changed',
    v_topic,
    true
  );
  return null;
end;
$$;

revoke all on function private.notify_board_change() from public, anon, authenticated;
