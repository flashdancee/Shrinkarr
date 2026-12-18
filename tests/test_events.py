import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from app_events import AppEvents
from artwork import Artwork, JellyfinError


class EventTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.events=AppEvents(self.root)

    def test_clear_events_by_snapshot(self):
        for msg in ('old','middle','new'): self.events.emit('Info','App',msg)
        v=self.events.version
        self.events.clear(v,[0,2])
        with self.assertRaises(ValueError): self.events.clear(v,[0])
        restored=AppEvents(self.root)
        self.assertEqual([e['message'] for e in restored.snapshot()['events']],['middle'])
        restored.clear(restored.version,[0])
        self.assertEqual(AppEvents(self.root).snapshot()['events'],[])

    def test_limit_reload_and_throttle(self):
        with patch('app_events.MAX_EVENTS',3):
            events=AppEvents(self.root)
            for i in range(4): events.emit('Info','App',str(i))
            for i in range(8): events.emit('Warning','Artwork','No match',throttle=True)
            restored=AppEvents(self.root)
            data=restored.snapshot()
            self.assertEqual([e['message'] for e in data['events']],['No match','3','2'])
            self.assertNotIn('events',restored.snapshot(data['version']))
            self.assertEqual(restored.path.stat().st_mode&0o777,0o600)
            self.assertEqual(len(restored.download().splitlines()),3)

    def test_log_io_failure_does_not_stop_worker(self):
        with patch('app_events.os.open',side_effect=PermissionError):
            self.events.emit('Info','App','In memory')
        self.assertFalse(self.events.snapshot()['saved'])
        self.assertIn(b'In memory',self.events.download())

    def test_artwork_outage_then_recovery(self):
        cache=self.root/'art'
        cache.mkdir()
        art=Artwork(self.root,cache,threading.Lock(),self.events.emit)
        art.config.update(key='test-key',url='http://test.invalid')
        movie=dict(type='Movie',scope='a'*20,path='Private file (2020).mkv')
        with patch('artwork.fetch',side_effect=[JellyfinError('Jellyfin server unreachable.'),[]]) as get:
            with patch('artwork.time.monotonic',return_value=100):
                art.lookup(movie)
                art.lookup(movie)
                self.assertEqual(get.call_count,1)
            with patch('artwork.time.monotonic',return_value=161):
                art.lookup(movie)
        log=self.events.download().decode()
        self.assertEqual(log.count('server unreachable'),1)
        self.assertIn('reachable again',log)
        self.assertIn('No unique library match',log)
        self.assertNotIn('test-key',log)
        self.assertNotIn('test.invalid',log)
        self.assertNotIn('Private file',log)
