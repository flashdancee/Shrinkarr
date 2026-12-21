from datetime import datetime
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import studio
import worker as w


class StudioTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        r=Path(temp.name)
        paths=patch.multiple(w,ROOT=r,MEDIA=r/'test-media',OUTPUT=r/'output',LAB=r/'.lab',
                             JOBS=r/'.lab/jobs',STATE=r/'.lab/queue.json',DEFAULT_FOLDER=r/'test-media')
        paths.start()
        self.addCleanup(paths.stop)
        self.lab=w.Lab()
        self.s=self.lab.studio
        self.c=dict(studio.DEFAULTS,folder=str(w.MEDIA),begin=23,end=6,enqueue=True)
        self.now=datetime(2026,1,1,23)
        for i in (1,2):
            self.lab.items[str(i)]=dict(id=i,title='Demo',type='TV',scope='demo',path=f'{i}.mkv',
                signature=[0,0,1,1,0],width=1920,height=800,kbps=9000,size=1,min=20,available=True)

    def test_midnight_and_disabled(self):
        self.assertEqual(studio.window(self.c,datetime(2026,1,2,5)), '2026-01-01')
        self.assertIsNone(studio.window(self.c,datetime(2026,1,2,6)))
        self.s.request(dict(action='save',config=self.c))
        self.s.automate(self.now)
        self.assertFalse(self.lab.settings['queue'])
        self.assertFalse(self.s.scanning)

    def test_dry_run_rules_and_manual_profiles(self):
        self.lab.settings['choices']['1']=2
        self.lab.items['2']['signature'][3]=time.time_ns()
        dry=self.s.request(dict(action='dry',config=dict(self.c,profile=3)))
        self.assertEqual(dry['count'],1)
        self.assertEqual(dry['rows'][0]['index'],2)
        self.assertFalse(self.lab.settings['queue'])
        self.lab.settings['keep']=[1]
        self.assertFalse(list(self.s.matches(self.c)))

    def test_no_automatic_replacement_or_manual_start(self):
        self.lab.destination['mode']='replace'
        with self.assertRaises(ValueError):
            self.s.request(dict(action='save',config=dict(self.c,enabled=True,start=True)))
        self.lab.destination['mode']='copy'
        self.lab.settings['queue']=[1]
        self.s.request(dict(action='save',config=dict(self.c,enabled=True,start=True)))
        with patch.object(self.lab,'start') as start:
            self.s.automate(self.now)
            self.assertEqual(self.lab.settings['queue'],[1,2])
            self.lab.settings['queue']=[]
            self.s.automate(datetime(2026,1,2,2))
            self.assertFalse(self.lab.settings['queue'])
            start.assert_not_called()

    def test_window_closes_without_cancelling_active_copy(self):
        self.s.request(dict(action='save',config=dict(self.c,enabled=True,start=True)))
        with patch.object(self.lab,'start') as start,patch.object(self.lab,'fill'):
            self.s.automate(self.now)
            start.assert_called_once()
            self.lab.running=True
            self.lab.active=dict(id=1,cancelled=False)
            self.s.automate(datetime(2026,1,2,6))
            self.assertFalse(self.lab.running)
            self.assertFalse(self.lab.active['cancelled'])

    def test_automation_ignores_indexed_destinations_even_without_scan(self):
        for key in ('archive','output'):
            self.lab.destination[key]=str(w.MEDIA/key)
        self.lab.items['1']['path']='archive/a.mkv'
        self.lab.items['2']['path']='output/nested/b.mkv'
        self.assertFalse(list(self.s.matches(self.c)))
        self.s.health(full=True)
        self.assertFalse(self.s.pending)

    def test_incremental_and_preemption(self):
        self.s.checks['1']=dict(windows=[])
        self.s.health()
        self.assertEqual(list(self.s.pending),['2'])
        a=self.s.reserve('',self.lab.items['2'],'health',w.initial()['profiles'][0],0)
        self.s.interrupt()
        self.assertTrue(a['cancelled'])
        self.s.bench={'total':2}
        with self.assertRaises(ValueError):self.s.interrupt()

    def test_large_scan_saves_per_file(self):
        self.lab.save()
        m=self.lab.items['1']
        a=self.s.reserve('',m,'health',w.initial()['profiles'][0],0)
        with patch.object(self.s,'execute',side_effect=lambda a,m,out:out.write_text('{}')):
            self.s.check_one(a,m)
        self.assertEqual(w.Lab().studio.checks['1']['windows'],[])

    def test_ledger_survives_history_removal(self):
        backup=w.OUTPUT.parent/'archive'/'old.mkv'
        backup.write_bytes(b'x'*5000)
        h=dict(job='1'*16,id=1,status='Completed',out=.2,at=1700000000000,
               detail='file.mkv · Original archived at '+str(backup))
        self.lab.remember(h)
        self.lab.history.clear()
        self.lab.save()
        restored=w.Lab().studio
        report=restored.analytics()
        self.assertEqual(report['tracked'],1)
        self.assertAlmostEqual(report['net'],.8-.000005)
        self.assertAlmostEqual(report['groups']['title'][0][1]['gb'],.8)
        backup.unlink()
        self.assertAlmostEqual(restored.analytics()['net'],.8)

    def test_audio_metadata_distinguishes_multiple_languages_and_descriptive_only(self):
        def track(label='',lang='eng',**flags):
            return dict(codec_type='audio',tags=dict(title=label,language=lang),disposition=flags)
        ad=track(visual_impaired=1)
        for tracks,filename,expected in [
            ([ad],'episode','only'),([track('Descriptive')],'episode','only'),
            ([track('English (AD)'),track('Audio Description')],'episode','only'),
            ([track('Described Video'),track('French','fra')],'episode','preferred'),
            ([ad,track('Director commentary')],'episode','preferred'),
            ([ad,track()],'With.Audio.Description','standard'),
            ([track(),track('Descriptive','fra')],'episode','standard'),
            ([track()],'Episode_with.Audio-Description','possible'),
            ([track()],'2000 AD','standard'),([track(lang='und')],'episode','unknown'),
            ([track(hearing_impaired=1)],'episode','standard'),
            ([dict(codec_type='subtitle',disposition=dict(visual_impaired=1))],'episode','missing')]:
            with self.subTest(tracks=tracks,filename=filename):
                self.assertEqual(w.playback.audio_status(tracks,filename),expected)

    def test_audio_flags_hold_automation_and_preserve_decoder_warnings(self):
        s=self.s
        self.lab.items['1'].update(audioStatus='only')
        self.lab.items['2'].update(audioStatus='standard')
        self.assertEqual([row['id'] for row in s.matches(self.c)],[2])
        report=s.request(dict(action='health'))
        self.assertEqual(report['audioCount'],1)
        self.assertEqual(report['checked'],0)
        self.assertEqual(report['rows'][0]['audioIssue'],'only')
        s.checks['1']=dict(windows=[dict(start=10,end=10,kind='video')])
        s.request(dict(action='ignoreAudio',id=1))
        self.assertEqual(len(list(s.matches(self.c))),2)
        self.assertEqual(s.request(dict(action='health'))['issues'],1)
        s.request(dict(action='restoreAudio'))
        self.assertEqual(s.audio_issue('1'),'only')
        s.request(dict(action='audioGuard',enabled=False))
        self.assertFalse(w.Lab().studio.data['audioGuard'])
        self.assertEqual(len(list(s.matches(self.c))),2)
        self.assertEqual(s.request(dict(action='health',audioOnly=True))['rows'],[])

    def test_old_index_held_until_probed(self):
        self.lab.items['1'].update(meta=2)
        self.assertEqual(len(list(self.s.matches(self.c))),1)
        self.s.checks['1']=dict(audioStatus='standard',windows=[])
        self.assertEqual(len(list(self.s.matches(self.c))),2)
