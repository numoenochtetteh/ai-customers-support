import logging

from app import db
from app.ai.decide import decide
from app.ai.schemas import Decision
from app.ai.request_control import EvaluationStopped
from app.config import settings
from app.gmail import (
    ESCALATED_LABEL, PROCESSED_LABEL, Gmail, find_sent_reply,
    format_thread, get_body, get_headers, has_attachments,
)
from app.guards import UnsafeAddress, allowed_address, mailbox, reply_recipient, skip_reason

logger = logging.getLogger(__name__)


class HumanReview(RuntimeError):
    pass


def handle_message(gmail: Gmail, message_id: str) -> None:
    with db.claim_event(message_id) as event:
        if event is None:  # Another worker owns it; do not label it as processed.
            return
        if event['status'] in ('processed', 'skipped'):
            gmail.add_label(message_id, PROCESSED_LABEL)
            return
        if event['review_required']:
            gmail.add_label(message_id, ESCALATED_LABEL)
            return
        try:
            status, result = process(gmail, message_id, event)
            # Commit completion before the label: label failures cannot reopen sends.
            db.finish_event(event['id'], status, result)
        except Exception as error:
            review = (isinstance(error, (HumanReview, EvaluationStopped)) or
                      event['attempts'] >= settings.processing_max_attempts)
            # Provider/transport exceptions can contain request bodies or credentials.
            detail = str(error) if isinstance(error, (HumanReview, EvaluationStopped)) else type(error).__name__
            db.fail_event(event['id'], detail + ': processing failed' +
                          ('; human review required' if review else '; retry pending'), review)
            if review:
                gmail.add_label(message_id, ESCALATED_LABEL)
            raise RuntimeError('Email processing failed; inspect event review status') from None
        gmail.add_label(message_id, PROCESSED_LABEL)
        logger.info('%s %s', message_id, status)


def process(gmail: Gmail, message_id: str, event: dict | None = None) -> tuple[str, dict]:
    # Keep the public helper callable, but require a durable claim for sending.
    if event is None:
        raise HumanReview('Email processing requires a durable event claim')
    message = gmail.get_message(message_id)
    try:
        headers = get_headers(message)
        reason = skip_reason(message, headers, gmail.address)
        if reason:
            return 'skipped', {'reason': reason}
        sender = allowed_address(headers.get('from', ''))
        reply_recipient(headers)
        thread = gmail.get_thread(message['threadId'])
        # Reject the whole thread if any participant falls outside the boundary.
        # This also prevents earlier, non-demo email content entering the prompt.
        for item in thread.get('messages', []):
            item_headers = get_headers(item)
            own_sent = ('SENT' in item.get('labelIds', []) and
                        mailbox(item_headers.get('from', '')) == mailbox(gmail.address))
            if own_sent:
                allowed_address(item_headers.get('to', ''))
                for field in ('cc', 'bcc'):
                    if item_headers.get(field):
                        allowed_address(item_headers[field])
            else:
                allowed_address(item_headers.get('from', ''))
                reply_recipient(item_headers)
    except UnsafeAddress:
        if event.get('reply_state') in ('sending', 'sent'):
            raise HumanReview('Previous delivery requires review; address boundary now rejects the thread') from None
        return 'skipped', {'reason': 'sender, recipient or thread outside allowed boundary'}

    sent = find_sent_reply(thread, message)
    decision = Decision.model_validate(event['reply_decision']) if event.get('reply_decision') else None
    if sent is None and event.get('sent_message_id'):
        # The durable successful Gmail response is evidence even if thread listing lags.
        sent = {'id': event['sent_message_id']}
    if sent is None and event.get('reply_state') in ('sending', 'sent'):
        raise HumanReview('Previous send outcome is unknown; do not resend')
    if sent is None and not event.get('_claimed', True):
        raise HumanReview('Processing attempt limit exhausted')
    if sent is not None and decision is None:
        # Legacy or manually sent reply: suppress duplicates; no guessed decision.
        raise HumanReview('Existing reply found without a saved decision')

    ticket_id = db.upsert_ticket(message['threadId'], sender, headers.get('subject', ''))
    db.save_message(ticket_id, message_id, 'in', sender, get_body(message))
    if sent is None:
        if gmail.is_escalated(thread):
            return 'skipped', {'reason': 'thread is escalated'}
        if not headers.get('message-id'):
            raise HumanReview('Missing inbound Message-ID')
        if decision is None:
            decision = decide(format_thread(thread, gmail.address), has_attachments(message))
            db.prepare_reply(event['id'], decision.model_dump())
        db.mark_sending(event['id'])  # Must commit before Gmail is contacted.
        try:
            sent = gmail.send_reply(message, decision.reply)
            if not sent.get('id'):
                raise HumanReview('Gmail returned no send identifier')
        except Exception:
            # Gmail may have accepted the request before the connection failed.
            try:
                sent = find_sent_reply(gmail.get_thread(message['threadId']), message)
            except Exception:
                raise HumanReview('Cannot reconcile send outcome') from None
            if sent is None:
                raise HumanReview('Ambiguous send outcome') from None

    db.mark_sent(event['id'], sent['id'])
    db.save_message(ticket_id, sent['id'], 'out', gmail.address, decision.reply)
    if decision.action == 'escalate':
        gmail.add_label(message_id, ESCALATED_LABEL)
        db.update_ticket(ticket_id, 'escalated', decision.section, decision.proposed_action)
    else:
        db.update_ticket(ticket_id, 'answered', decision.section)
    return 'processed', decision.model_dump()
