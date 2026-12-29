import asyncio
import base64
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser
import tempfile
import ssl
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from pydantic_ai.exceptions import ModelConnectionError, ModelHTTPError
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from app import db, pipeline
from app.config import settings
from app.gmail import Gmail, ESCALATED_LABEL, PROCESSED_LABEL, find_sent_reply, reply_message_id
from app.guards import UnsafeAddress, mailbox, reply_recipient
from app.ai.schemas import Decision
from app.ai.request_control import ControlledModel, EvaluationStopped, RequestGate
from evals.test_request_control import Clock


def message(sender='demo@example.com', mid='in', **headers):
    values = {'from': sender, 'message-id': f'<{mid}@example.com>', 'subject': 'Test', **headers}
    return {'id': mid, 'threadId': 'thread', 'labelIds': ['INBOX'], 'payload': {
        'headers': [{'name': k, 'value': v} for k, v in values.items()],
        'mimeType': 'text/plain', 'body': {'data': base64.urlsafe_b64encode(b'test content').decode()}}}


def sent_reply():
    result = message('support@example.com', 'sent', **{'in-reply-to': '<in@example.com>', 'to': 'demo@example.com'})
    result['labelIds'] = ['SENT']
    return result


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.event = {'id': 1, 'status': 'processing', 'attempts': 1, 'review_required': False,
                      'reply_state': None, 'reply_decision': None, '_claimed': True}
        self.gmail = MagicMock(spec=Gmail)
        self.gmail.address = 'support@example.com'
        self.gmail.get_message.return_value = message()
        self.gmail.get_thread.return_value = {'messages': [message()]}
        self.gmail.is_escalated.return_value = False
        self.gmail.send_reply.return_value = {'id': 'sent'}
        self.decision = Decision(action='reply', section='shipping', reply='Test reply', reason='Test')
        def mock(target, **kwargs):
            p = patch(target, **kwargs)
            self.addCleanup(p.stop)
            return p.start()
        mock('app.config.settings.demo_allowed_senders', new='demo@example.com')
        mock('app.config.settings.demo_allowlist_enabled', new=True)
        @contextmanager
        def claim(_):
            yield self.event
        self.claim = mock('app.db.claim_event', side_effect=claim)
        self.decide = mock('app.pipeline.decide', return_value=self.decision)
        self.upsert = mock('app.db.upsert_ticket', return_value=10)
        self.save = mock('app.db.save_message')
        self.update = mock('app.db.update_ticket')
        self.finish = mock('app.db.finish_event', side_effect=lambda _, status, result: self.event.update(status=status))
        self.fail = mock('app.db.fail_event', side_effect=lambda _, error, review: self.event.update(status='failed', review_required=review))
        self.prepare = mock('app.db.prepare_reply', side_effect=lambda _, decision: self.event.update(reply_state='prepared', reply_decision=decision))
        self.sending = mock('app.db.mark_sending', side_effect=lambda _: self.event.update(reply_state='sending'))
        self.sent = mock('app.db.mark_sent', side_effect=lambda _, mid: self.event.update(reply_state='sent', sent_message_id=mid))

    def run_message(self):
        pipeline.handle_message(self.gmail, 'in')

    def test_disallowed_sender_never_reaches_ai_or_content_storage(self):
        self.gmail.get_message.return_value = message('outsider@example.com')
        self.run_message()
        self.decide.assert_not_called()
        self.upsert.assert_not_called()
        self.save.assert_not_called()
        self.gmail.send_reply.assert_not_called()
        self.assertEqual(self.event['status'], 'skipped')

    def test_disallowed_reply_to(self):
        self.gmail.get_message.return_value = message(**{'reply-to': 'outsider@example.com'})
        self.run_message()
        self.save.assert_not_called()
        self.decide.assert_not_called()

    def test_disallowed_history(self):
        self.gmail.get_thread.return_value = {'messages': [message('outsider@example.com'), message()]}
        self.run_message()
        self.upsert.assert_not_called()
        self.decide.assert_not_called()

    def test_disallowed_previous_outgoing_recipient(self):
        outgoing = sent_reply()
        outgoing['payload']['headers'].append({'name': 'cc', 'value': 'outside@example.com'})
        self.gmail.get_thread.return_value = {'messages': [message(), outgoing]}
        self.run_message()
        self.upsert.assert_not_called()
        self.decide.assert_not_called()

    def test_duplicate_routing_header_is_rejected(self):
        incoming = message()
        incoming['payload']['headers'].append({'name': 'From', 'value': 'outside@example.com'})
        self.gmail.get_message.return_value = incoming
        self.run_message()
        self.upsert.assert_not_called()
        self.decide.assert_not_called()

    def test_attempt_limit_still_reconciles_a_sent_reply(self):
        self.event.update(attempts=settings.processing_max_attempts, _claimed=False,
                          reply_state='sending', reply_decision=self.decision.model_dump())
        self.gmail.get_thread.return_value = {'messages': [message(), sent_reply()]}
        self.run_message()
        self.gmail.send_reply.assert_not_called()
        self.assertEqual(self.event['status'], 'processed')

    def test_empty_allowlist_is_closed(self):
        with patch.object(settings, 'demo_allowed_senders', ''):
            self.run_message()
        self.decide.assert_not_called()

    def test_active_claim_does_not_label(self):
        self.event = None
        self.run_message()
        self.gmail.add_label.assert_not_called()
        self.gmail.get_message.assert_not_called()

    def test_success_and_completed_event_are_idempotent(self):
        self.run_message()
        self.run_message()
        self.gmail.send_reply.assert_called_once()
        self.decide.assert_called_once()
        self.assertEqual(self.event['reply_state'], 'sent')

    def test_sent_reply_reconciled_before_ai(self):
        self.event.update(reply_state='sending', reply_decision=self.decision.model_dump())
        self.gmail.get_thread.return_value = {'messages': [message(), sent_reply()]}
        self.run_message()
        self.gmail.send_reply.assert_not_called()
        self.decide.assert_not_called()
        self.assertEqual(self.event['status'], 'processed')

    def test_legacy_reply_never_resent(self):
        self.gmail.get_thread.return_value = {'messages': [message(), sent_reply()]}
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.gmail.send_reply.assert_not_called()
        self.assertTrue(self.event['review_required'])

    def test_interrupted_send_without_evidence_needs_review(self):
        self.event.update(reply_state='sending', reply_decision=self.decision.model_dump())
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.gmail.send_reply.assert_not_called()
        self.assertTrue(self.event['review_required'])

    def test_ambiguous_send_not_retried(self):
        self.gmail.send_reply.side_effect = TimeoutError('secret must not be recorded')
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.run_message()
        self.gmail.send_reply.assert_called_once()
        self.assertTrue(self.event['review_required'])
        self.assertNotIn('secret', str(self.fail.call_args))
        self.assertNotIn(unittest.mock.call('in', PROCESSED_LABEL), self.gmail.add_label.call_args_list)

    def test_ambiguous_send_with_positive_evidence_completes(self):
        self.gmail.send_reply.side_effect = TimeoutError()
        self.gmail.get_thread.side_effect = [{'messages': [message()]}, {'messages': [message(), sent_reply()]}]
        self.run_message()
        self.assertEqual(self.event['status'], 'processed')
        self.gmail.send_reply.assert_called_once()

    def test_db_failure_after_send_does_not_resend(self):
        self.save.side_effect = [None, RuntimeError('DB down'), None, None]
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.run_message()
        self.gmail.send_reply.assert_called_once()
        self.assertEqual(self.event['status'], 'processed')

    def test_failure_persisting_send_result_reconciles(self):
        self.sent.side_effect = RuntimeError('DB down')
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.sent.side_effect = None
        self.gmail.get_thread.return_value = {'messages': [message(), sent_reply()]}
        self.run_message()
        self.gmail.send_reply.assert_called_once()

    def test_label_failure_does_not_reopen_event(self):
        self.gmail.add_label.side_effect = RuntimeError('label failed')
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.assertEqual(self.event['status'], 'processed')
        self.fail.assert_not_called()
        self.gmail.add_label.side_effect = None
        self.run_message()
        self.gmail.send_reply.assert_called_once()

    def test_prepared_decision_survives_interruption(self):
        self.event.update(reply_state='prepared', reply_decision=self.decision.model_dump())
        self.run_message()
        self.decide.assert_not_called()
        self.gmail.send_reply.assert_called_once()

    def test_mark_sending_failure_prevents_send(self):
        self.sending.side_effect = RuntimeError('connection lost')
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.gmail.send_reply.assert_not_called()

    def test_failed_reconciliation_is_terminal(self):
        self.gmail.send_reply.side_effect = TimeoutError()
        self.gmail.get_thread.side_effect = [{'messages': [message()]}, TimeoutError()]
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.assertTrue(self.event['review_required'])
        self.gmail.send_reply.assert_called_once()

    def test_no_send_id_is_ambiguous(self):
        self.gmail.send_reply.return_value = {}
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.assertTrue(self.event['review_required'])

    def test_exhausted_ai_is_failed_review_not_success(self):
        self.decide.side_effect = EvaluationStopped('retry exhausted')
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.assertEqual(self.event['status'], 'failed')
        self.assertTrue(self.event['review_required'])
        self.gmail.add_label.assert_called_once_with('in', ESCALATED_LABEL)

    def test_exhausted_processing_limit(self):
        self.event.update(attempts=settings.processing_max_attempts, _claimed=False)
        with self.assertRaises(RuntimeError):
            self.run_message()
        self.decide.assert_not_called()
        self.assertTrue(self.event['review_required'])

    def test_escalation_business_rule_preserved(self):
        self.decide.return_value = self.decision.model_copy(update={'action': 'escalate', 'proposed_action': 'refund'})
        self.run_message()
        self.gmail.send_reply.assert_called_once()
        self.update.assert_called_once_with(10, 'escalated', 'shipping', 'refund')


class GmailTests(unittest.TestCase):
    def test_strict_address_parsing(self):
        self.assertEqual(mailbox('Demo <DEMO@example.com>'), 'demo@example.com')
        for bad in ('', 'x', 'a@example.com, b@example.com', 'a@example.com\r\nBcc: b@example.com', 'a@@example.com'):
            with self.subTest(bad=bad), self.assertRaises(UnsafeAddress):
                mailbox(bad)

    def test_real_send_builder_validates_and_disables_retries(self):
        gmail = Gmail.__new__(Gmail)
        gmail.users = MagicMock()
        with patch.object(settings, 'demo_allowed_senders', 'demo@example.com'):
            gmail.send_reply(message(), 'reply')
            kwargs = gmail.users.messages().send.call_args.kwargs
            parsed = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(kwargs['body']['raw']))
            self.assertEqual(parsed['To'], 'demo@example.com')
            self.assertEqual(parsed['Message-ID'], reply_message_id('in'))
            send = gmail.users.messages.return_value.send
            send.return_value.execute.assert_called_once_with(num_retries=0)
            with self.assertRaises(UnsafeAddress):
                gmail.send_reply(message(**{'reply-to': 'outside@example.com'}), 'reply')
            send.assert_called_once()

    def test_reconciliation_requires_sent_label_and_exact_link(self):
        inbound = message()
        candidate = sent_reply()
        self.assertEqual(find_sent_reply({'messages': [candidate]}, inbound), candidate)
        candidate['labelIds'] = []
        self.assertIsNone(find_sent_reply({'messages': [candidate]}, inbound))
        self.assertIsNone(find_sent_reply({'messages': [sent_reply()]}, message(mid='other')))


class DatabaseTests(unittest.TestCase):
    def test_claim_lock_busy_is_not_claimed(self):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = {'locked': False}
        with patch.object(db, 'connect') as connect, patch.object(db, 'start_event') as start:
            connect.return_value.__enter__.return_value = conn
            with db.claim_event('in') as event:
                self.assertIsNone(event)
            start.assert_not_called()

    def test_claim_releases_on_error_and_uses_same_session(self):
        conn = MagicMock()
        conn.closed = False
        conn.execute.return_value.fetchone.return_value = {'locked': True}
        with patch('psycopg.connect') as connect, patch.object(db, 'start_event', return_value={'id': 1}):
            connect.return_value.__enter__.return_value = conn
            with self.assertRaises(RuntimeError):
                with db.claim_event('in'):
                    db.mark_sending(1)
                    raise RuntimeError('interrupted')
            self.assertEqual(connect.call_count, 1)
            self.assertIn('pg_advisory_unlock', conn.execute.call_args.args[0])
            self.assertIsNone(db._claim_connection.get())

    def test_reclaim_query_is_bounded_and_recovers_processing(self):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = {'id': 1}
        with patch.object(db, 'connect') as connect:
            connect.return_value.__enter__.return_value = conn
            event = db.start_event('in')
        sql, args = conn.execute.call_args.args
        self.assertIn("('failed', 'processing')", sql)
        self.assertIn('not events.review_required', sql)
        self.assertEqual(args, ('in', settings.processing_max_attempts))
        self.assertTrue(event['_claimed'])

    def test_poller_recovers_messages_outside_inbox(self):
        from app import poller
        with patch.object(poller, 'Gmail') as factory, patch.object(db, 'recovery_message_ids', return_value=['old']), patch.object(poller, 'handle_message') as handle:
            factory.return_value.list_new_message_ids.return_value = ['old', 'new']
            self.assertEqual(poller.poll_once(), 2)
            self.assertEqual([call.args[1] for call in handle.call_args_list], ['old', 'new'])


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock = Clock()
        self.path = Path(self.temp.name) / 'history.json'
        self.gate = RequestGate(self.path, clock=self.clock, sleep=self.clock.sleep)

    async def test_connection_error_is_bounded_and_paced(self):
        model = ControlledModel(FunctionModel(lambda *_: ModelResponse(parts=[])), self.gate)
        with patch.object(model.wrapped, 'request', side_effect=ModelConnectionError('test', 'reset')) as request:
            with self.assertRaises(EvaluationStopped):
                await model.request([], None, None)
        self.assertEqual(request.call_count, 4)
        self.assertEqual(self.gate.sent, 4)
        for backoff in (2, 4, 8):
            self.assertIn(backoff, self.clock.waits)

    async def test_nonretryable_http_fails_once(self):
        model = ControlledModel(FunctionModel(lambda *_: ModelResponse(parts=[])), self.gate)
        with patch.object(model.wrapped, 'request', side_effect=ModelHTTPError(401, 'test')) as request:
            with self.assertRaises(EvaluationStopped):
                await model.request([], None, None)
        self.assertEqual(request.call_count, 1)

    async def test_connection_retry_respects_provider_delay(self):
        model = ControlledModel(FunctionModel(lambda *_: ModelResponse(parts=[])), self.gate)
        with patch.object(model.wrapped, 'request', side_effect=[
                ModelConnectionError('test', 'timeout', retry_after=35), ModelResponse(parts=[])]):
            await model.request([], None, None)
        self.assertIn(35, self.clock.waits)

    async def test_permanent_tls_error_is_not_retried(self):
        model = ControlledModel(FunctionModel(lambda *_: ModelResponse(parts=[])), self.gate)
        error = ModelConnectionError('test', 'certificate')
        error.__cause__ = ssl.SSLCertVerificationError('invalid certificate')
        with patch.object(model.wrapped, 'request', side_effect=error) as request:
            with self.assertRaises(EvaluationStopped):
                await model.request([], None, None)
        self.assertEqual(request.call_count, 1)

    async def test_daily_quota_blocks_runtime_and_larger_budget_after_restart(self):
        gate = RequestGate(self.path, budget=2, clock=self.clock, sleep=self.clock.sleep, sticky=False)
        model = ControlledModel(FunctionModel(lambda *_: ModelResponse(parts=[])), gate)
        with patch.object(model.wrapped, 'request', side_effect=ModelHTTPError(429, 'test', {'quotaId': 'PerDay'})):
            with self.assertRaises(EvaluationStopped):
                await model.request([], None, None)
        fresh = RequestGate(self.path, budget=20, clock=self.clock, sleep=self.clock.sleep, sticky=False)
        with self.assertRaises(EvaluationStopped):
            await fresh.acquire()
        self.clock.now += 86401
        await fresh.acquire()

    async def test_gate_coordinates_independent_threads_and_event_loops(self):
        # Small real spacing makes this an offline concurrency test, not a quota wait.
        def worker():
            gate = RequestGate(self.path, budget=3, interval=0.03)
            asyncio.run(gate.acquire())
        await asyncio.gather(asyncio.to_thread(worker), asyncio.to_thread(worker))
        import json
        starts = json.loads(self.path.read_text())
        self.assertEqual(len(starts), 2)
        self.assertGreaterEqual(starts[1] - starts[0], 0.029)

    async def test_cancelled_gate_releases_lock(self):
        entered = asyncio.Event()
        async def hold():
            async with self.gate.locked():
                entered.set()
                await asyncio.Future()
        task = asyncio.create_task(hold())
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(self.gate.acquire(), 1)

    async def test_cooldown_learned_during_pacing_prevents_next_request(self):
        await self.gate.acquire()
        other = RequestGate(self.path, clock=self.clock, sleep=self.clock.sleep)
        async def sleep_with_provider_response(delay):
            # A concurrent request receives a quota delay while this one waits.
            await other.defer(300)
            await self.clock.sleep(delay)
        self.gate.sleep = sleep_with_provider_response
        with self.assertRaises(EvaluationStopped):
            await asyncio.wait_for(self.gate.acquire(), 1)
        self.assertEqual(self.gate.sent, 1)

    async def test_provider_cooldown_survives_restart(self):
        model = ControlledModel(FunctionModel(lambda *_: ModelResponse(parts=[])), self.gate)
        with patch.object(model.wrapped, 'request', side_effect=ModelHTTPError(429, 'test', headers={'Retry-After': '300'})):
            with self.assertRaises(EvaluationStopped):
                await model.request([], None, None)
        fresh = RequestGate(self.path, clock=self.clock, sleep=self.clock.sleep)
        with self.assertRaises(EvaluationStopped):
            await fresh.acquire()
        self.clock.now += 301
        fresh = RequestGate(self.path, clock=self.clock, sleep=self.clock.sleep)
        await fresh.acquire()

    async def test_production_models_share_gate_and_tool_followups(self):
        from app.ai.classifier import classifier
        from app.ai.agent import support_agent
        from pydantic_ai.models.google import GoogleModel
        self.assertIs(classifier.model.gate, support_agent.model.gate)
        starts = []
        async def request(model, messages, settings, parameters):
            starts.append(self.clock())
            if len(starts) == 1:
                output = {'section': 'shipping', 'language': 'English', 'needs_human': False,
                          'reason': 'Test', 'acknowledgement': 'Thanks'}
            elif len(starts) == 2:
                return ModelResponse(parts=[ToolCallPart('get_section', {'section': 'shipping'}, tool_call_id='kb')])
            else:
                output = {'action': 'reply', 'reply': 'Test reply', 'reasoning': 'Fixture',
                          'enough_information': True, 'promises_an_action': False}
            return ModelResponse(parts=[ToolCallPart('final_result', output)])
        with (patch.object(classifier.model, 'gate', self.gate), patch.object(support_agent.model, 'gate', self.gate),
              patch.object(GoogleModel, 'request', new=request),
              patch.object(db, 'get_section', return_value=[{'title': 'Test', 'content': 'Fixture'}])):
            await classifier.run('Test')
            await support_agent.run('Test')
        self.assertEqual(len(starts), 3)
        self.assertTrue(all(b-a >= 12.1 - 1e-6 for a, b in zip(starts, starts[1:])))
