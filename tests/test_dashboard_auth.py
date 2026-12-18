import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dashboard_auth import COOKIE, DashboardAuth


class DashboardAuthTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.auth=DashboardAuth(self.path)
        self.peer='127.0.0.1'
        self.password='only a test passphrase'
        self.setup=dict(action='setup',code=self.auth.bootstrap.read_text(),newPassword=self.password)

    def submit(self,body,session=''):
        return self.auth.submit(body,{'Cookie':COOKIE+'='+session},self.peer)

    def test_enroll_and_expire(self):
        with self.assertRaises(PermissionError): self.submit(dict(self.setup,code='incorrect'))
        with self.assertRaises(ValueError): self.submit(dict(self.setup,newPassword='abc'))
        session=self.submit(self.setup)
        self.assertFalse(self.auth.bootstrap.exists())
        self.assertEqual(self.auth.file.stat().st_mode & 0o777,0o600)
        self.assertNotIn(self.password,self.auth.file.read_text())
        with self.assertRaises(ValueError): self.submit(self.setup)
        cookie={'Cookie':COOKIE+'='+session}
        self.assertEqual(self.auth.session(cookie),session)
        with patch('dashboard_auth.time.monotonic',return_value=1e15):
            self.assertIsNone(self.auth.session(cookie))
        self.auth=DashboardAuth(self.path)
        self.assertIsNone(self.auth.session(cookie))
        session=self.submit(dict(action='login',password=self.password))
        self.submit(dict(action='logout'),session)
        self.assertFalse(self.auth.sessions)

    def test_password_change_revokes_other_sessions(self):
        first=self.submit(self.setup)
        second=self.submit(dict(action='login',password=self.password))
        body=dict(action='change',password=self.password,newPassword='another example passphrase')
        with self.assertRaises(PermissionError): self.submit(body)
        with self.assertRaises(PermissionError): self.submit(dict(body,password='wrong'),second)
        fresh=self.submit(body,first)
        self.assertEqual(list(self.auth.sessions),[fresh])
        with self.assertRaises(PermissionError): self.submit(dict(action='login',password=self.password))

    def test_four_character_minimum(self):
        session=self.submit(dict(self.setup,newPassword='1234'))
        change=dict(action='change',password='1234')
        with self.assertRaises(ValueError): self.submit(dict(change,newPassword='abc'),session)
        self.assertTrue(self.submit(dict(change,newPassword='abcd'),session))
        self.assertTrue(self.submit(dict(action='login',password='abcd')))

    def test_rate_limit(self):
        for _ in range(5):
            with self.assertRaises(PermissionError): self.submit(dict(self.setup,code='wrong'))
        with self.assertRaisesRegex(PermissionError,'Too many'): self.submit(self.setup)
