-- Apply with workers stopped. Existing statuses/API consumers remain compatible.
alter table events
  add column review_required boolean not null default false,
  add column reply_state text check (reply_state in ('prepared', 'sending', 'sent')),
  add column reply_decision jsonb,
  add column sent_message_id text;

-- Older workers did not persist a send intent. Unfinished legacy events may
-- already have delivered a reply: reconcile Sent mail, never blindly resend.
update events set reply_state = 'sending'
where status in ('processing', 'failed');

create index events_recovery_idx on events (id)
where status in ('processing', 'failed') and not review_required;
