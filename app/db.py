import psycopg
from contextlib import contextmanager
from contextvars import ContextVar
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.config import settings


_claim_connection = ContextVar('claim_connection', default=None)


@contextmanager
def connect():
    existing = _claim_connection.get()
    if existing is not None:
        # Never reconnect inside a claim: loss of the session means loss of its lock.
        yield existing
    else:
        with psycopg.connect(settings.database_url, autocommit=True, row_factory=dict_row) as conn:
            yield conn


@contextmanager
def claim_event(gmail_message_id: str):
    """Session lock survives long AI waits and is released on worker disconnect.

    Unlike a time lease, a healthy slow worker cannot be stolen by another poll.
    All writes and the pre-send state transition use the same locked session.
    """
    with connect() as conn:
        locked = conn.execute(
            'select pg_try_advisory_lock(hashtextextended(%s, 0)) as locked',
            (gmail_message_id,),
        ).fetchone()['locked']
        if not locked:
            yield None
            return
        token = _claim_connection.set(conn)
        try:
            yield start_event(gmail_message_id)
        finally:
            _claim_connection.reset(token)
            if not conn.closed:
                conn.execute('select pg_advisory_unlock(hashtextextended(%s, 0))', (gmail_message_id,))


def start_event(gmail_message_id: str) -> dict | None:
    """Start/recover an attempt under claim_event's session lock.

    Terminal/exhausted rows are returned with _claimed=False for reconciliation.
    """
    with connect() as conn:
        event = conn.execute(
            """
            insert into events (gmail_message_id) values (%s)
            on conflict (gmail_message_id) do update
              set attempts = events.attempts + 1, status = 'processing', error = null
              where events.status in ('failed', 'processing')
                and events.attempts < %s and not events.review_required
            returning *
            """,
            (gmail_message_id, settings.processing_max_attempts),
        ).fetchone()
        if event:
            event['_claimed'] = True
            return event
        event = conn.execute(
            'select * from events where gmail_message_id = %s', (gmail_message_id,)
        ).fetchone()
        if event:
            event['_claimed'] = False
        return event


def finish_event(event_id: int, status: str, result: dict) -> None:
    with connect() as conn:
        conn.execute(
            "update events set status = %s, result = %s, processed_at = now() where id = %s",
            (status, Jsonb(result), event_id),
        )


def fail_event(event_id: int, error: str, review_required: bool = False) -> None:
    with connect() as conn:
        conn.execute(
            "update events set status = 'failed', error = %s, review_required = %s where id = %s",
            (error, review_required, event_id),
        )


def prepare_reply(event_id: int, decision: dict) -> None:
    with connect() as conn:
        conn.execute("update events set reply_state = 'prepared', reply_decision = %s where id = %s",
                     (Jsonb(decision), event_id))


def mark_sending(event_id: int) -> None:
    with connect() as conn:
        conn.execute("update events set reply_state = 'sending' where id = %s", (event_id,))


def mark_sent(event_id: int, gmail_message_id: str) -> None:
    with connect() as conn:
        conn.execute("update events set reply_state = 'sent', sent_message_id = %s where id = %s",
                     (gmail_message_id, event_id))


def recovery_message_ids(limit: int = 100) -> list[str]:
    with connect() as conn:
        return [row['gmail_message_id'] for row in conn.execute(
            """select gmail_message_id from events
               where status in ('processing', 'failed') and not review_required
               order by id limit %s""", (limit,),
        ).fetchall()]


def upsert_ticket(gmail_thread_id: str, customer_email: str, subject: str) -> int:
    with connect() as conn:
        row = conn.execute(
            """
            insert into tickets (gmail_thread_id, customer_email, subject)
            values (%s, %s, %s)
            on conflict (gmail_thread_id) do update set updated_at = now()
            returning id
            """,
            (gmail_thread_id, customer_email, subject),
        ).fetchone()
        return row["id"]


def update_ticket(
    ticket_id: int, status: str, category: str | None = None, proposed_action: str | None = None
) -> None:
    with connect() as conn:
        conn.execute(
            """
            update tickets
            set status = %s, category = coalesce(%s, category),
                proposed_action = %s, updated_at = now()
            where id = %s
            """,
            (status, category, proposed_action, ticket_id),
        )


def save_message(
    ticket_id: int, gmail_message_id: str, direction: str, from_address: str, body: str
) -> None:
    with connect() as conn:
        conn.execute(
            """
            insert into messages (ticket_id, gmail_message_id, direction, from_address, body)
            values (%s, %s, %s, %s, %s)
            on conflict (gmail_message_id) do nothing
            """,
            (ticket_id, gmail_message_id, direction, from_address, body),
        )


def list_sections() -> list[str]:
    with connect() as conn:
        rows = conn.execute("select distinct section from knowledge_base order by section").fetchall()
        return [row["section"] for row in rows]


def get_section(section: str) -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "select title, content from knowledge_base where section = %s order by id",
            (section,),
        ).fetchall()



def list_events(limit: int = 100) -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "select * from events order by id desc limit %s",
            (limit,),
        ).fetchall()


def list_tickets(limit: int = 100) -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "select * from tickets order by updated_at desc limit %s",
            (limit,),
        ).fetchall()


def list_messages(ticket_id: int) -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "select * from messages where ticket_id = %s order by id",
            (ticket_id,),
        ).fetchall()


def list_knowledge_base() -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "select * from knowledge_base order by section, id"
        ).fetchall()


def update_knowledge_base_entry(
    entry_id: int, title: str, content: str
) -> dict | None:
    with connect() as conn:
        return conn.execute(
            """
            update knowledge_base
            set title = %s, content = %s, updated_at = now()
            where id = %s
            returning *
            """,
            (title, content, entry_id),
        ).fetchone()
