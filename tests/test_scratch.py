import os
from pathlib import Path
import tempfile
import time
import unittest

from scratch import Scratch,remote_stats


class StorageTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.jobs=self.root/'jobs'
        self.disk=Scratch(self.jobs)
        self.job=self.jobs/('a'*16)
        self.job.mkdir(parents=True)

    def test_policy_and_manual_cleanup(self):
        old=self.job/'rftune-23-2.mkv'
        new=self.job/'result.mkv'
        old.write_bytes(b'old')
        new.write_bytes(b'new')
        (self.job/'job.log').write_bytes(b'log')
        os.utime(old,(time.time()-90000,)*2)
        self.disk.automatic(0)
        self.assertTrue(old.exists())
        data=self.disk.automatic(24)
        self.assertEqual((data['count'],data['leftovers'],data['logs']),(1,3,3))
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())
        self.assertEqual(self.disk.inspect(age=0)['last']['removed'],3)
        self.assertFalse(new.exists())
        self.assertTrue((self.job/'job.log').exists())

    def test_skip_links_and_unknown_files(self):
        target=self.root/'result.mkv'
        target.write_bytes(b'source')
        (self.job/'pair.webm').symlink_to(target)
        (self.jobs/('c'*16)).symlink_to(self.root)
        os.link(target,self.job/'result.mkv')
        (self.job/'original.mkv').write_bytes(b'keep')
        (self.job/'preview.mkv').write_bytes(b'video')
        self.assertEqual(self.disk.inspect([self.job.name],age=0)['working'],5)
        self.assertEqual(self.disk.inspect(age=0)['last']['removed'],5)
        self.assertEqual(target.read_bytes(),b'source')
        self.assertEqual({p.name for p in self.job.iterdir()},{'result.mkv','original.mkv','pair.webm'})
        alias=self.root/'alias'
        alias.symlink_to(self.jobs)
        self.assertTrue(Scratch(alias).inspect(age=0)['error'])

    def test_worker_data(self):
        data=self.disk.inspect()
        self.assertEqual(remote_stats(dict(data,token='no'))['used'],data['used'])
        self.assertNotIn('token',remote_stats(dict(data,token='no')))
        for bad in [dict(data,count=-5),dict(data,free='1234'),{},None]:
            self.assertIsNone(remote_stats(bad))
