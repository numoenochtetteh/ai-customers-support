"""Offline test runner: fake configuration and deny network/database access."""
import os
import socket
from contextvars import ContextVar
import unittest
from unittest.mock import patch


def main():
    # Windows asyncio uses loopback sockets for its internal wake-up socketpair.
    # Permit only that standard-library operation, never outbound connections.
    pairing = ContextVar('offline_socketpair', default=False)
    original_pair, original_connect = socket.socketpair, socket.socket.connect

    def socketpair(*args, **kwargs):
        token = pairing.set(True)
        try:
            return original_pair(*args, **kwargs)
        finally:
            pairing.reset(token)

    def connect(sock, address):
        if pairing.get() and address[0] in ('127.0.0.1', '::1'):
            return original_connect(sock, address)
        raise AssertionError('Offline: network forbidden')

    fake = {
        'GOOGLE_CLIENT_ID': 'offline', 'GOOGLE_CLIENT_SECRET': 'offline',
        'GOOGLE_REFRESH_TOKEN': 'offline', 'GOOGLE_API_KEY': 'offline',
        'DATABASE_URL': 'postgresql://offline:offline@invalid/offline',
        'CLASSIFIER_MODEL': 'google:gemini-helium', 'AGENT_MODEL': 'google:gemini-helium',
        'DEMO_ALLOWLIST_ENABLED': 'true', 'DEMO_ALLOWED_SENDERS': 'demo@example.com',
        'GEMINI_REQUEST_HISTORY': '.runtime/offline-unused.json',
        'PYDANTIC_AI_NO_BANNER': '1', 'PYDANTIC_AI_NO_VERSION_CHECK': '1',
    }
    with (patch.dict(os.environ, fake), patch('dotenv.load_dotenv'),
          patch('socket.socketpair', new=socketpair),
          patch('socket.socket.connect', new=connect),
          patch('socket.create_connection', side_effect=AssertionError('Offline: network forbidden')),
          patch('pydantic_ai.models.ALLOW_MODEL_REQUESTS', False),
          patch('psycopg.connect', side_effect=AssertionError('Offline: real database forbidden'))):
        loader = unittest.TestLoader()
        suite = unittest.TestSuite([
            loader.discover('evals', pattern='test_*.py'),
            loader.discover('tests', pattern='test_*.py', top_level_dir='tests'),
        ])
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
