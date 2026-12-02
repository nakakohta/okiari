drop policy if exists "okiari users can send board broadcasts" on realtime.messages;

-- Preserve authenticated subscriptions. Only the API and database triggers publish board events.
create policy "board broadcasts require a trusted sender"
on realtime.messages
as restrictive
for insert
to anon, authenticated
with check (
  extension is distinct from 'broadcast'
  or (select realtime.topic()) not like 'board:%'
);
