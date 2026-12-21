from datetime import datetime
from pathlib import Path
import shutil
import subprocess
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

    def test_audio_track_evidence_and_stream_order(self):
        tracks=w.playback.audio_tracks([
            dict(codec_type='video'),
            dict(codec_type='audio',tags=dict(language='eng',title='Descriptive'),disposition=dict(default=1)),
            dict(codec_type='subtitle'),
            dict(codec_type='audio',disposition=dict(visual_impaired=1)),
            dict(codec_type='audio',tags=dict(handler_name='Director commentary')),
            dict(codec_type='audio',tags=dict(title='Main',language='fra')),
            dict(codec_type='audio')])
        self.assertEqual([t['kind'] for t in tracks],['Descriptive','Descriptive','Commentary','Standard','Unknown'])
        self.assertIn('No visual impairment flag',tracks[0]['reason'])
        self.assertIn('Descriptive',tracks[0]['reason'])
        self.assertTrue(tracks[0]['default'])
        self.assertIn('flag set',tracks[1]['reason'])
        self.assertIn('Handler',tracks[2]['reason'])

    def test_audio_preview_bounds_cancellation_and_cache(self):
        m=self.lab.items['1']
        m.update(audioStatus='preferred')
        body=dict(health='1',index='audio',start=1199,track=1,preview='unique')
        with patch.object(studio,'checked_file',return_value='checked.mkv'), \
             patch.object(w,'probe',return_value=(1200,dict(audioTracks=[{},{}]))) as probe, \
             patch.object(w.playback,'review_clip') as clip:
            def generate(path,start,*,track,cancel):
                self.assertEqual((path,start,track),('checked.mkv',1180,1))
                self.s.request(dict(action='cancelReview',preview='other'))
                self.assertFalse(cancel.is_set())
                self.s.request(dict(action='cancelReview',preview='unique'))
                self.assertTrue(cancel.is_set())
            clip.side_effect=generate
            self.s.request(dict(action='audioTracks',id='1'))
            self.assertEqual(len(self.s.request(dict(action='health'))['rows'][0]['tracks']),2)
            self.s.review(body)
            for bad in [dict(track=-1),dict(track=2),dict(track=True),dict(start=-1),dict(start='10'),dict(start=1201)]:
                with self.assertRaises(ValueError):self.s.review({**body,**bad})
            self.assertFalse(self.s.previews)
            probe.assert_called_once()
            clip.assert_called_once()
            self.s.request(dict(action='ignoreAudio',id='1'))
            with self.assertRaises(ValueError):self.s.review(body)

    def test_cancel_stops_running_preview_and_releases_slot(self):
        cancel=studio.threading.Event()
        def interrupted(timeout):
            cancel.set()
            raise subprocess.TimeoutExpired('ffmpeg',timeout)
        with patch.object(subprocess,'Popen') as launch:
            proc=launch.return_value.__enter__.return_value
            proc.poll.return_value=None
            proc.communicate.side_effect=interrupted
            with self.assertRaisesRegex(ValueError,'cancelled'):
                w.playback.review_clip('test.mkv',0,track=1,cancel=cancel)
            proc.kill.assert_called_once()
            proc.poll.return_value=proc.returncode=0
            proc.communicate.side_effect=None
            proc.communicate.return_value=(b'mdat',None)
            self.assertEqual(w.playback.review_clip('test.mkv',10),b'mdat')
            args=launch.call_args.args[0]
            self.assertIn('0:a:0?',args)
            self.assertEqual(args[args.index('-ss')+1],'3')

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'Requires FFmpeg')
    def test_audio_review_plays_selected_stream(self):
        w.MEDIA.mkdir(exist_ok=True)
        path=w.MEDIA/'1.mkv'
        ffmpeg=['ffmpeg','-nostdin','-v','error']
        subprocess.run(ffmpeg+['-f','lavfi','-i','color=s=160x90:r=8','-f','lavfi','-i','anullsrc',
            '-f','lavfi','-i','sine=frequency=440','-t','2','-map','0:v','-map','1:a','-map','2:a',
            '-c:v','ffv1','-c:a','aac','-metadata:s:a:0','language=fra','-metadata:s:a:1','language=eng',
            '-disposition:a:1','visual_impaired',str(path)],check=True)
        m=self.lab.items['1']
        m.update(signature=w.stamp(path),min=2/60,audioStatus='preferred')
        tracks=self.s.audio_tracks('1')
        self.assertEqual([t['language'] for t in tracks],['fra','eng'])
        self.assertEqual(tracks[0]['channels'],2)
        self.assertEqual(tracks[1]['kind'],'Descriptive')
        for i in (0,1):
            clip=self.s.review(dict(health='1',index='audio',track=i,start=0))
            pcm=subprocess.check_output(ffmpeg+['-i','pipe:0','-map','0:a','-f','u8','-'],input=clip)
            self.assertEqual(max(pcm)>132,i==1)
        path.write_bytes(b'changed')
        with self.assertRaises(ValueError):self.s.review(dict(health='1',index='audio'))

    def test_old_index_held_until_probed(self):
        self.lab.items['1'].update(meta=2)
        self.assertEqual(len(list(self.s.matches(self.c))),1)
        self.s.checks['1']=dict(audioStatus='standard',windows=[])
        self.assertEqual(len(list(self.s.matches(self.c))),2)

    def test_health_dates_folder_and_depth(self):
        from health import PLAN
        now=time.time()
        self.lab.items['1'].update(path='Series/Season 1/episode.mkv',addedAt=now-4*86400)
        self.lab.items['2'].update(path='Series/Season 10/episode.mkv',signature=[0,0,1,0,0])
        def count(**kw):
            return self.s.request(dict(action='healthPlan',plan=dict(PLAN,**kw)))['count']
        self.assertEqual(count(days=1),0)
        self.assertEqual(count(days=7),1)
        self.assertEqual(count(days=30,include=True),2)
        self.assertEqual(count(days=0,folder=str(w.MEDIA/'Series/Season 1')),1)
        for bad in [dict(days=-1),dict(days=True),dict(days=3651),dict(depth='fast'),dict(folder='/')]:
            with self.assertRaises(ValueError):count(**bad)
        self.s.checks['1']=dict(depth='metadata',windows=[])
        self.assertEqual(count(depth='metadata'),0)
        self.assertEqual(count(depth='sample'),1)
        self.s.checks['1'].update(depth='sample')
        self.assertEqual(count(depth='deep'),1)
        self.assertEqual(count(depth='sample'),0)
        self.assertEqual(count(depth='sample',skip=False),1)

    def test_health_legacy_date_fallback_and_skips(self):
        from health import PLAN
        now=int(time.time())
        old=now-10*86400
        recent=now-3600
        first,second=self.lab.items.values()
        for item in (first,second):item['signature'][3]=recent*10**9
        first.update(addedAt=old,createdAt=recent)
        second.update(createdAt=old)
        with patch.object(w,'stamp',side_effect=AssertionError):
            self.assertEqual(self.s.select_health(PLAN)[1]['count'],0)
            first['addedAt']=None
            second['createdAt']=now+86400
            self.s.checks['1']=dict(depth='deep',windows=[])
            info=self.s.request(dict(action='healthPlan',plan=PLAN))
            self.assertEqual(info['dateSources'],dict(discovered=0,created=1,modified=1))
            self.assertEqual((info['count'],info['skipped'],info['unknown']),(1,1,0))
            self.s.health(plan=PLAN,source='Scheduled')
            self.assertEqual(list(self.s.pending),['2'])

    def test_health_missing_and_future_dates(self):
        from health import PLAN
        for item in self.lab.items.values():
            item['signature'][3]=time.time_ns()+86400*10**9
            item['signature'][4]=time.time_ns()
        self.lab.items['1']['addedAt']=time.time()-100
        self.lab.items['2']['addedAt']='invalid'
        info=self.s.select_health(PLAN)[1]
        self.assertEqual(info['dateSources']['discovered'],1)
        self.assertEqual((info['count'],info['unknown']),(1,1))
        for option in (dict(include=True),dict(days=0)):
            self.assertEqual(self.s.select_health(dict(PLAN,**option))[1]['count'],2)

    def test_legacy_birth_times_match_stamp_even_with_partial_stat_output(self):
        first,second=self.lab.items.values()
        first['signature']=[2,3,4,5100000000,6000000000]
        second['signature']=[2,7,4,5100000000,6000000000]
        with patch.object(subprocess,'run') as stat:
            stat.return_value.stdout=b'0 2 3 4 5 6\n1234 2 7 4 5 6\n'
            w.cache_creation_dates([first,second])
            self.assertNotIn('createdAt',first)
            self.assertEqual(second['createdAt'],1234)
            stat.side_effect=FileNotFoundError
            w.cache_creation_dates([first])
            self.assertNotIn('createdAt',first)

    def test_dedicated_schedule_survives_restart_and_toggle(self):
        from health import SCHEDULE,PLAN
        c=dict(SCHEDULE,enabled=True,at='01:15',repeat='weekly',plan=dict(PLAN,days=0,maxWorkers=2))
        for item in self.lab.items.values():item['root']=str(w.ROOT/'external')
        self.lab.save()
        self.assertFalse(self.s.schedule_info()['schedule']['enabled'])
        self.s.set_schedule(c,self.now)
        s=w.Lab().studio
        self.assertEqual(s.schedule_info()['nextRun'],'2026-01-04 01:15')
        self.assertFalse(s.data['config']['enabled'])
        s.tick_health(datetime(2026,1,4,1,14))
        self.assertFalse(s.scanning)
        s.lab.running=True
        s.tick_health(datetime(2026,1,4,1,15))
        self.assertFalse(s.scanning)
        s.lab.running=False
        now=datetime(2026,1,4,1,16)
        s.tick_health(now)
        self.assertEqual(list(s.pending),['1','2'])
        self.assertEqual(s.run['source'],'Scheduled')
        self.assertEqual(s.schedule_info()['nextRun'],'2026-01-11 01:15')
        s.automate(now)
        self.assertTrue(s.scanning)
        s.set_schedule(dict(c,enabled=False),now)
        self.assertTrue(s.scanning)
        s.finish_health('Stopped')
        s=w.Lab().studio
        self.assertEqual(s.schedule_info()['schedule'],dict(c,enabled=False))
        s.tick_health(datetime(2026,1,12))
        self.assertFalse(s.scanning)
        self.assertEqual(s.data['healthRuns'][0]['status'],'Stopped')
        self.assertFalse(s.lab.settings['queue'])

    def test_schedule_validation_and_rollover(self):
        from health import SCHEDULE,next_run
        for bad in [dict(at='24:00'),dict(at='3am'),dict(enabled=1),dict(repeat='always'),dict(plan={})]:
            with self.assertRaises(ValueError):self.s.set_schedule(dict(SCHEDULE,**bad),self.now)
        self.assertEqual(next_run(SCHEDULE,self.now),datetime(2026,1,2,2).timestamp())
        self.assertEqual(next_run(dict(SCHEDULE,repeat='monthly'),self.now),datetime(2026,2,1,2).timestamp())

    def test_paused_queued_and_old_workers(self):
        from health import PLAN
        p=dict(PLAN,days=0)
        self.s.request(dict(action='check',plan=p))
        self.s.request(dict(action='pauseHealth',paused=True))
        self.s.dispatch()
        self.assertFalse(self.s.active)
        self.s.request(dict(action='queueHealth',plan=dict(p,depth='deep')))
        self.s.request(dict(action='pauseHealth',paused=False))
        self.lab.pool.config['local']=False
        self.lab.pool.live['old']={'studio':True}
        with patch.object(self.s,'nodes',return_value=['old']),patch.object(self.lab.pool,'online',return_value=True),patch.object(studio.threading,'Thread') as launch:
            self.lab.pool.workers['old']=dict(name='Worker',enabled=True)
            self.s.dispatch()
            launch.assert_not_called()
            self.s.finish_health('Stopped')
            self.s.tick_health(self.now)
            self.assertEqual(self.s.run['source'],'Queued')
            self.s.dispatch()
            launch.assert_called_once()
            self.assertEqual(self.s.active['old']['depth'],'deep')

    def test_lighter_scan_keeps_playback_findings(self):
        from health import merge_result
        old=dict(windows=[dict(kind='video',start=14,end=15)])
        for depth in ['sample','metadata']:
            merged=merge_result(old,dict(depth=depth,windows=[],audioStatus='only'))
            self.assertEqual(merged['windows'],old['windows'])
            self.assertEqual(merged['depth'],'deep')
            self.assertEqual(merged['audioStatus'],'only')
        self.assertEqual(merge_result(old,dict(depth='deep',windows=[]))['windows'],[])

    def test_sample_clips_and_metadata(self):
        with patch.object(w,'probe',return_value=(1200,dict(audioStatus='standard'))),patch.object(
                studio.playback,'locate',return_value={}) as locate,patch('builtins.print'):
            self.assertEqual(studio.diagnose(Path('fixture'),'metadata')['audioStatus'],'standard')
            locate.assert_not_called()
            studio.diagnose(Path('fixture'),'sample')
            self.assertEqual([x.kwargs['clip'] for x in locate.call_args_list],[(i*200+95,10) for i in range(6)])

    def test_fresh_scan_keeps_original_added_date_and_undated_entries(self):
        w.MEDIA.mkdir(exist_ok=True)
        path=w.MEDIA/'fixture.mkv'
        path.write_bytes(b'original')
        with patch.object(w,'probe',return_value=(120,dict(codec_name='h264',height=720,width=1280))):
            self.lab.scan()
            key=next(k for k,m in self.lab.items.items() if m['available'])
            self.assertGreater(self.lab.items[key]['addedAt'],0)
            for added in [42,None]:
                self.lab.items[key]['addedAt']=added
                ready,errors=self.lab.collect(w.MEDIA,False,{},fresh=True)
                self.assertEqual(errors,0)
                self.assertEqual(ready[key].get('addedAt'),added)
            path.write_bytes(b'new version')
            ready,errors=self.lab.collect(w.MEDIA,False,{},fresh=True)
            self.assertEqual(errors,0)
            self.assertNotIn(key,ready)
            self.assertGreater(next(iter(ready.values()))['addedAt'],42)

    def test_metadata_refills_immediately_and_respects_worker_limit(self):
        from health import PLAN
        p=dict(PLAN,days=0,depth='metadata',maxWorkers=1)
        for bad in (-1,True,34,2.5,'2'):
            with self.assertRaises(ValueError):self.s.validate_plan(dict(p,maxWorkers=bad))
        self.lab.pool.workers['node']=dict(name='Worker',enabled=True)
        self.lab.pool.live['node']=dict(studio=True,healthModes=True)
        self.s.health(plan=p)
        with patch.object(self.s,'nodes',return_value=['','node']),patch.object(
                self.lab.pool,'online',return_value=True),patch.object(
                studio.threading,'Thread') as launch,patch.object(
                self.s,'execute',side_effect=lambda a,m,out:out.write_text('{}')):
            self.s.dispatch()
            self.assertEqual(list(self.s.active),[''])
            self.assertEqual(launch.call_count,1)
            self.s.check_one(self.s.active[''],self.lab.items['1'])
            self.assertEqual(launch.call_count,2)
            self.assertEqual(self.s.active['']['id'],2)
            self.s.check_one(self.s.active[''],self.lab.items['2'])
            self.assertFalse(self.s.scanning)
            self.assertEqual(self.s.data['healthRuns'][0]['done'],2)

    def test_rolling_rates_count_successes_and_age_out_while_waiting(self):
        from health import PLAN
        self.s.health(plan=dict(PLAN,days=0,depth='metadata'))
        m=self.lab.items['1']
        a=self.s.reserve('',m,'health',w.initial()['profiles'][0],0)
        a['depth']='metadata'
        for t in (1,2,28):
            self.s.run['seconds']=t
            self.s.health_result(a,m,dict(windows=[]))
        self.s.health_result(a,m,dict(windows=[],error='incomplete'))
        for t,expected in [(30,6),(31,4),(32,2),(58,0)]:
            self.s.run['seconds']=t
            self.s.metadata_rates()
            self.assertEqual(self.s.health_info()['workers'][0]['speeds'][-1],expected)

    def test_worker_speed_survives_gaps_but_not_the_end_of_a_scan(self):
        from health import PLAN
        self.s.health(plan=dict(PLAN,days=0,depth='metadata'))
        for _ in range(2):
            m=self.lab.items[self.s.pending.popleft()]
            a=self.s.reserve('',m,'health',w.initial()['profiles'][0],0)
            a.update(depth='metadata',started=time.monotonic()-.3)
            busy=self.s.health_info()
            self.assertEqual(busy['workers'],busy['active'])
            self.assertEqual(busy['workers'][0]['id'],m['id'])
            # Queue preemption prevents another assignment during this gap.
            self.lab.running=True
            self.s.ticked=time.monotonic()-1.1
            with patch.object(self.s,'execute',side_effect=lambda a,m,out:out.write_text('{}')):
                self.s.check_one(a,m)
            self.assertFalse(self.s.active)
            self.lab.running=False
            gap=self.s.health_info()
            self.assertFalse(gap['active'])
            self.assertIsNone(gap['workers'][0]['id'])
            self.assertEqual(gap['remaining'],len(self.s.pending))
            self.assertEqual(len(gap['workers'][0]['speeds']),gap['run']['done'])
        self.s.finish_health('Completed')
        self.assertEqual(self.s.health_info()['workers'],[])
        self.s.health(full=True)
        self.assertEqual(self.s.health_info()['workers'],[])
