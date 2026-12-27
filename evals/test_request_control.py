"""Offline checks: python -m unittest evals.test_request_control -v."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from evals.request_control import ControlledModel, EvaluationStopped, RequestGate, retry_delay


class Clock:
    def __init__(self):
        self.now = 100000.0
        self.waits = []

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


class RequestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock = Clock()
        self.path = Path(self.temp.name) / 'history.json'
        self.gate = RequestGate(self.path, clock=self.clock, sleep=self.clock.sleep)

    async def test_spacing_persistence_and_budget(self):
        starts = []
        for _ in range(5):
            await self.gate.acquire()
            starts.append(self.clock())
        restarted = RequestGate(self.path, budget=6, clock=self.clock, sleep=self.clock.sleep)
        await restarted.acquire()
        self.assertGreater(self.clock() - starts[0], 60)
        with self.assertRaises(EvaluationStopped):
            await restarted.acquire()
        self.clock.now += 86401
        fresh = RequestGate(self.path, budget=6, clock=self.clock, sleep=self.clock.sleep)
        await fresh.acquire()

    async def test_retries_and_provider_delay(self):
        model = ControlledModel(FunctionModel(lambda *_: ModelResponse(parts=[])), self.gate)
        seen = []
        async def request(*args):
            seen.append(self.clock())
            if len(seen) == 1:
                raise ModelHTTPError(429, 'test', {'error': {'details': [{'retryDelay': '25s'}]}})
            if len(seen) == 2:
                raise ModelHTTPError(503, 'test', headers={'Retry-After': '30'})
            return ModelResponse(parts=[])
        with patch.object(model.wrapped, 'request', side_effect=request):
            await model.request([], None, None)
        self.assertEqual(len(seen), 3)
        self.assertGreaterEqual(seen[1] - seen[0], 25)
        self.assertGreaterEqual(seen[2] - seen[1], 30)
        self.assertEqual(self.gate.sent, 3)

    async def test_daily_quota_stops_without_retry(self):
        model = ControlledModel(FunctionModel(lambda *_: ModelResponse(parts=[])), self.gate)
        error = ModelHTTPError(429, 'test', {'quotaId': 'GenerateRequestsPerDayPerModel-FreeTier'})
        with patch.object(model.wrapped, 'request', side_effect=error) as request:
            with self.assertRaises(EvaluationStopped):
                await model.request([], None, None)
        self.assertEqual(request.call_count, 1)
        restarted = RequestGate(self.path, clock=self.clock, sleep=self.clock.sleep)
        with self.assertRaises(EvaluationStopped):
            await restarted.acquire()

    async def test_bounded_retries(self):
        model = ControlledModel(FunctionModel(lambda *_: ModelResponse(parts=[])), self.gate)
        with patch.object(model.wrapped, 'request', side_effect=ModelHTTPError(503, 'test')) as request:
            with self.assertRaises(EvaluationStopped):
                await model.request([], None, None)
        self.assertEqual(request.call_count, 4)

    async def test_long_delay_stops_instead_of_retrying_early(self):
        model = ControlledModel(FunctionModel(lambda *_: ModelResponse(parts=[])), self.gate)
        with patch.object(model.wrapped, 'request', side_effect=ModelHTTPError(429, 'test', headers={'Retry-After': '300'})) as request:
            with self.assertRaises(EvaluationStopped):
                await model.request([], None, None)
        self.assertEqual(request.call_count, 1)

    async def test_actual_runner_single_loop_and_existing_scoring(self):
        from evals import run_evals as runner
        loops = []
        calls = []
        async def fake_request(model, messages, settings, parameters):
            loops.append(asyncio.get_running_loop())
            calls.append(parameters)
            return ModelResponse(parts=[ToolCallPart('final_result', {
                'section': 'other', 'language': 'English', 'needs_human': True,
                'reason': 'Unsupported topic', 'acknowledgement': 'A colleague will reply.',
            })])
        from app import db
        from pydantic_ai.models.google import GoogleModel
        from evals.request_control import RequestGate as RealGate
        def make_gate(path, budget):
            return RealGate(path, budget, clock=self.clock, sleep=self.clock.sleep)
        with patch.object(GoogleModel, 'request', new=fake_request), patch.object(runner, 'RequestGate', side_effect=make_gate), patch('psycopg.connect', side_effect=AssertionError('No DB permitted')):
            status = await runner.evaluate_selected(runner.dataset.cases[-2:], 20, self.path)
        self.assertEqual(status, 0)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(loop is asyncio.get_running_loop() for loop in loops))

    async def test_support_tool_followup_is_paced_on_same_loop(self):
        from evals import run_evals as runner
        from pydantic_ai.models.google import GoogleModel
        from app import db
        loops, starts = [], []
        async def fake_request(model, messages, settings, parameters):
            loops.append(asyncio.get_running_loop())
            starts.append(self.clock())
            if len(starts) == 1:
                output = {'section':'paddle-boards', 'language':'English', 'needs_human':False,
                          'reason':'Sizes', 'acknowledgement':'Thank you.'}
            elif len(starts) == 2:
                return ModelResponse(parts=[ToolCallPart('get_section', {'section':'paddle-boards'}, tool_call_id='kb')])
            else:
                output = {'action':'reply', 'reply':'Test board size.', 'reasoning':'Fixture',
                          'enough_information':True, 'promises_an_action':False}
            return ModelResponse(parts=[ToolCallPart('final_result', output)])
        def make_gate(path, budget):
            return RequestGate(path, budget, clock=self.clock, sleep=self.clock.sleep)
        with patch.object(GoogleModel, 'request', new=fake_request), patch.object(runner, 'RequestGate', side_effect=make_gate), patch.object(db, 'get_section', return_value=[{'title':'Test', 'content':'Synthetic size.'}]) as kb, patch('psycopg.connect', side_effect=AssertionError('No DB permitted')):
            status = await runner.evaluate_selected(runner.dataset.cases[:1], 20, self.path)
        self.assertEqual(status, 0)
        self.assertEqual(kb.call_count, 1)
        self.assertEqual(len(starts), 3)
        self.assertTrue(all(b - a >= 12 for a, b in zip(starts, starts[1:])))
        self.assertTrue(all(loop is asyncio.get_running_loop() for loop in loops))


if __name__ == '__main__':
    unittest.main()
