"""Tests construct a disposable project, never scan or write real titles."""
import copy
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

import worker as w


class WorkerTest(unittest.TestCase):
    def setUp(self):
        w.LAB.mkdir(exist_ok=True)
        temp=tempfile.TemporaryDirectory(dir=w.LAB)
        self.addCleanup(temp.cleanup)
        self.root=r=Path(temp.name)
        patcher=patch.multiple(w,ROOT=r,MEDIA=r/'test-media',OUTPUT=r/'output',LAB=r/'.lab',
                               JOBS=r/'.lab/jobs',STATE=r/'.lab/queue.json')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.series=w.MEDIA/'Test'/'Season 1'
        self.series.mkdir(parents=True)
        self.media=self.series/'Test.S01E01.Pilot.1080p.mkv'
        self.media.write_bytes(b'test')
        mock_probe=patch.object(w,'probe',return_value=(100,dict(width=1920,height=800,codec_name='hevc')))
        self.probe=mock_probe.start()
        self.addCleanup(mock_probe.stop)

    def test_portable_configuration_roundtrip(self):
        lab=w.Lab()
        lab.settings['threshold']=5200
        lab.settings['profiles'][0]['audio']=160
        lab.art.configure(dict(action='preferences',sources=['frame'],limitMB=222))
        lab.art.config['key']='example-secret'
        backup=lab.configuration()
        self.assertNotIn('example-secret',json.dumps(backup))
        self.assertNotIn(str(self.root),json.dumps(backup))
        lab.settings['threshold']=1000
        lab.art.configure(dict(action='preferences',sources=['frame'],limitMB=45))
        lab.request(dict(action='restoreConfig',rev=lab.rev,config=backup))
        self.assertEqual(lab.configuration(),backup)
        self.assertEqual(lab.art.config['key'],'example-secret')
        self.assertEqual(w.Lab().configuration(),backup)

    def test_invalid_restore_and_busy_queue(self):
        lab=w.Lab()
        before=lab.configuration()
        def restore(c):
            lab.request(dict(action='restoreConfig',rev=lab.rev,config=c))
        for key,value in [('version',2),('cleanupHours',-5),('credentials',{}),('artwork',{})]:
            with self.assertRaises(ValueError): restore(dict(before,**{key:value}))
        bad=copy.deepcopy(before)
        bad['settings']['profiles'][1]['min']=1799
        with self.assertRaises(ValueError): restore(bad)
        self.assertEqual(lab.configuration(),before)
        lab.settings['queue']=[next(iter(lab.items.values()))['id']]
        with self.assertRaisesRegex(ValueError,'empty queue'): restore(before)
        self.assertEqual(lab.configuration(),before)
        old_queue=lab.settings['queue'][:]
        lab.request(dict(action='finishSetup',defaults={'Movie':2,'TV':2},rev=lab.rev,threshold=4400))
        self.assertEqual(lab.settings['queue'],old_queue)
        self.assertEqual(lab.settings['choices'][str(old_queue[0])],0)
        self.assertTrue(w.Lab().setup_done)

    def test_run_totals_survive_history_limit_and_restart(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        def finish(n,status='Completed'):
            lab.remember(dict(id=m['id'],job=f'{n:016x}',at=n*1000,status=status,
                              out=m['size']/2,average=15,duration=10,playback={}))
        lab.running=True
        lab.current_run=dict(w.totals(),started=0)
        lab.settings['auto']=True
        lab.settings['queue']=[m['id']]
        for n in range(101): finish(n)
        self.assertIsNone(lab.last_run)
        lab.settings['queue']=[]
        lab.remotes={'busy':{}}
        finish(101)
        self.assertIsNone(lab.last_run)
        lab.remotes.clear()
        finish(102)
        self.assertEqual(lab.last_run['count'],103)
        lab.current_run=dict(w.totals(),started=103000)
        lab.running=False
        finish(103,'Stopped')
        lab.save()
        lab=w.Lab()
        self.assertEqual(len(lab.history),100)
        self.assertEqual(lab.overall['count'],103)
        self.assertEqual(lab.last_run['seconds'],1030)
        self.assertEqual(lab.last_run['finished'],102000)

    def test_seed_totals_once_from_cleared_history(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        lab.history=[dict(job='a'*16,id=m['id'],status='Completed',out=1,cleared=True,playback={})]
        lab.save()
        data=json.loads(w.STATE.read_text())
        del data['overall']
        w.STATE.write_text(json.dumps(data))
        migrated=w.Lab()
        self.assertEqual(migrated.overall['count'],1)
        self.assertIsNone(migrated.last_run)
        self.assertEqual(w.Lab().overall['count'],1)

    def test_clear_restore_history(self):
        lab=w.Lab()
        a,b='a'*16,'b'*16
        lab.history=[dict(id=1,job=j,status='Completed',playback={}) for j in (a,b)]
        def change(*jobs,action='clearHistory'):
            lab.request(dict(action=action,rev=lab.rev,jobs=list(jobs)))
        lab.history[1]['replacement']=dict(status='Waiting for import')
        with self.assertRaises(ValueError): change(a,b)
        self.assertNotIn('cleared',lab.history[0])
        del lab.history[1]['replacement']
        with self.assertRaises(ValueError): change(a,'x')
        change(a)
        lab=w.Lab()
        self.assertTrue(lab.history[0]['cleared'])
        self.assertNotIn('cleared',lab.history[1])
        change(a,action='restoreHistory')
        self.assertNotIn('cleared',lab.history[0])
        change(a,b)
        self.assertTrue(all(h['cleared'] for h in lab.history))

    def test_frame_fallback_respects_selected_sources(self):
        lab=w.Lab()
        scope=next(iter(lab.by_scope))
        lab.art.configure(dict(action='preferences',limitMB=100,sources=['jellyfin']))
        with patch.object(w.subprocess,'run') as extract:
            self.assertIsNone(lab.thumbnail(scope))
            extract.assert_not_called()
            lab.art.configure(dict(action='preferences',limitMB=100,sources=['frame']))
            extract.return_value.stdout=b'RIFFexample'
            self.assertEqual(lab.thumbnail(scope),b'RIFFexample')
            self.assertEqual(lab.art.public()['usedBytes'],11)
            lab.art.configure(dict(action='preferences',limitMB=100,sources=['jellyfin']))
            self.assertIsNone(lab.thumbnail(scope))
            extract.assert_called_once()

    def test_immediate_scan_skips_empty_files_and_links(self):
        (self.root/'private.mkv').write_bytes(b'not media')
        (w.MEDIA/'link.mkv').symlink_to(self.root/'private.mkv')
        (w.MEDIA/'empty.mkv').touch()
        lab=w.Lab()
        self.assertEqual(len(lab.items),1)
        self.probe.assert_called_once_with(self.media)
        self.assertEqual(lab.errors,1)
        self.assertNotIn('waiting',lab.snapshot())
        with self.assertRaises(ValueError): w.stamp(self.root/'private.mkv')
        with self.assertRaises(ValueError): w.stamp(w.MEDIA/'link.mkv')

    def test_changed_during_probe_retains_previous_index(self):
        lab=w.Lab()
        original=lab.items.copy()
        self.media.write_bytes(b'different')
        def change(path):
            path.write_bytes(b'changed again')
            return self.probe.return_value
        self.probe.side_effect=change
        lab.begin_scan(w.MEDIA)
        self.assertTrue(lab.scanner.acquire(timeout=3))
        lab.scanner.release()
        self.assertEqual(lab.scan_info['errors'],1)
        self.assertNotIn('waiting',lab.scan_info)
        self.assertIn('Previous index retained',lab.scan_info['message'])
        self.assertEqual(lab.items,original)

    def test_scan_progress_pause_resume_and_unreadable(self):
        lab=w.Lab()
        original=lab.items.copy()
        (self.series/'Z.mkv').write_bytes(b'new')
        (self.series/'empty.mkv').touch()
        (self.series/'.hidden.mkv').touch()
        (self.series/'link.mp4').symlink_to(self.media)
        entered,release=threading.Event(),threading.Event()
        def slow_probe(path):
            entered.set()
            release.wait(4)
            return self.probe.return_value
        self.probe.side_effect=slow_probe
        self.addCleanup(release.set)
        lab.begin_scan(w.MEDIA)
        self.assertTrue(entered.wait(3))
        with lab.lock:
            lab.check_started-=5
            lab.scan_started-=5
        status=lab.snapshot(lab.rev)['scanInfo']
        self.assertEqual((status['phase'],status['total'],status['checked']),('checking',3,1))
        self.assertEqual(status['latest']['title'],'Test')
        self.assertNotIn('signature',status['latest'])
        self.assertIn(status['latest']['scope'],lab.scan_art)
        self.assertGreater(status['rate'],0)
        self.assertGreaterEqual(status['remaining'],10)
        lab.request(dict(action='pauseScan',rev=lab.rev))
        release.set()
        self.assertFalse(lab.scanner.acquire(timeout=.1))
        self.assertEqual(lab.items,original)
        paused=lab.snapshot(lab.rev)['scanInfo']
        self.assertTrue(paused['paused'])
        with patch.object(w.time,'monotonic',return_value=lab.scan_paused_at+60):
            self.assertEqual(lab.scan_snapshot()['elapsed'],paused['elapsed'])
        lab.request(dict(action='resumeScan',rev=lab.rev))
        self.assertTrue(lab.scanner.acquire(timeout=3))
        lab.scanner.release()
        self.assertEqual(lab.scan_info['checked'],3)
        self.assertEqual(lab.scan_info['errors'],1)
        self.assertEqual(lab.scan_info['found'],2)
        self.assertFalse(lab.scan_art)
        self.assertEqual(self.probe.call_count,2)

    def test_discovery_previews_unindexed_episode_without_probing(self):
        lab=w.Lab()
        series=w.MEDIA/'New Show'/'Season 1'
        series.mkdir(parents=True)
        clip=series/'New.Show.S01E02.The.Sequel.mkv'
        clip.write_bytes(b'new')
        reached,release=threading.Event(),threading.Event()
        def walk(*args,**kwargs):
            yield str(series),[],[clip.name]
            reached.set()
            release.wait(4)
        self.probe.reset_mock()
        with patch.object(w.os,'walk',walk):
            lab.begin_scan(w.MEDIA)
            try:
                self.assertTrue(reached.wait(2))
                status=lab.snapshot(lab.rev)['scanInfo']
                self.assertEqual(status['phase'],'counting')
                self.assertEqual(status['discovered'],1)
                self.assertEqual(status['folders'],1)
                latest=status['latest']
                self.assertEqual(latest['title'],'New Show')
                self.assertEqual(latest['subtitle'],'S01E02 · The Sequel')
                self.assertEqual(latest['type'],'TV')
                self.assertNotIn(latest['scope'],lab.by_scope)
                self.assertNotIn('path',latest)
                with patch.object(w.subprocess,'run') as process:
                    process.return_value.stdout=b'RIFFframe'
                    self.assertEqual(lab.thumbnail(latest['scope']),b'RIFFframe')
                    self.assertIn(str(clip),process.call_args.args[0])
                self.probe.assert_not_called()
            finally:
                lab.request(dict(action='cancelScan',rev=lab.rev))
                release.set()
                self.assertTrue(lab.scanner.acquire(timeout=3))
                lab.scanner.release()
        self.assertFalse(lab.scan_art)
        self.assertIsNone(lab.scan_discovery)
        self.assertEqual(len(lab.items),1)

    def test_cancel_paused_counting_keeps_index(self):
        lab=w.Lab()
        original=lab.items.copy()
        self.media.unlink()
        with lab.lock:
            lab.begin_scan(w.MEDIA)
            status=lab.request(dict(action='pauseScan',rev=lab.rev))['scanInfo']
            self.assertEqual(status['phase'],'counting')
            self.assertNotIn('total',status)
            self.assertNotIn('remaining',status)
        lab.request(dict(action='cancelScan',rev=lab.rev))
        self.assertTrue(lab.scanner.acquire(timeout=3))
        lab.scanner.release()
        self.assertIn('cancelled',lab.scan_info['message'])
        self.assertEqual(lab.items,original)
        self.assertFalse(lab.scan_info['running'])
        self.assertFalse(lab.scan_info['paused'])

    def test_remount_keeps_preferences_but_drops_replacement_consent(self):
        import shutil
        other=self.series/'Test.S01E02.mkv'
        other.write_bytes(b'other')
        lab=w.Lab()
        a,b=sorted(lab.items.values(),key=lambda item:item['path'])
        key=str(a['id'])
        lab.settings.update(queue=[a['id']],keep=[b['id']],choices={key:3},
                            ranges={key:{'min':2100,'max':2600}})
        lab.confirmed_replacements.add(a['id'])
        for path in (self.media,other):
            duplicate=path.with_suffix('.new')
            shutil.copy2(path,duplicate)
            duplicate.replace(path)
        lab.scan()
        self.assertFalse(lab.confirmed_replacements)
        self.assertNotEqual(lab.items[key]['signature'],a['signature'])
        self.assertEqual(lab.items[key]['signature'],w.stamp(self.media,w.MEDIA))
        self.assertNotIn('fingerprint',lab.snapshot()['items'][key])
        restored=w.Lab()
        self.assertEqual(restored.settings['queue'],[a['id']])
        self.assertEqual(restored.settings['keep'],[b['id']])
        idx,p=w.plan(restored.settings,restored.items[key])
        self.assertEqual((idx,p['min'],p['max']),(3,2100,2600))
        self.assertEqual(self.probe.call_count,4)

    def test_ambiguous_same_size_change_held_until_review(self):
        lab=w.Lab()
        original=next(iter(lab.items.values()))
        lab.settings['queue']=[original['id']]
        ts=self.media.stat().st_mtime_ns
        self.media.write_bytes(b'edit')
        w.os.utime(self.media,ns=(ts,ts))
        lab.scan()
        current=next(m for m in lab.items.values() if m['available'])
        self.assertNotEqual(current['id'],original['id'])
        self.assertTrue(current['reviewSource'])
        self.assertFalse(lab.settings['queue'])
        self.assertEqual(lab.settings['keep'],[current['id']])
        lab.scan()
        self.assertEqual(lab.settings['keep'],[current['id']])
        lab.request(dict(action='save',settings=dict(lab.settings,keep=[]),rev=lab.rev))
        self.assertNotIn('reviewSource',lab.items[str(current['id'])])
        self.assertFalse(w.Lab().settings['keep'])

    def test_legacy_index_seeds_once_only_on_unchanged_source(self):
        lab=w.Lab()
        old=next(iter(lab.items.values()))
        del old['fingerprint']
        lab.settings['queue']=[old['id']]
        lab.scan()
        self.assertTrue(lab.items[str(old['id'])]['fingerprint'])
        self.probe.assert_called_once()
        del lab.items[str(old['id'])]['fingerprint']
        with patch.object(w,'stamp',return_value=[99,10,*old['signature'][2:]]):
            lab.scan()
        self.assertFalse(lab.settings['queue'])
        self.assertEqual(len(lab.settings['keep']),1)

    def test_scan_omits_both_storage_trees(self):
        lab=w.Lab()
        for mode in ('copy','replace'):
            dest=w.MEDIA/mode
            (dest/'nested').mkdir(parents=True)
            self.destination(lab,mode,dest)
            (dest/'nested'/'movie.mkv').write_bytes(b'copy')
            with self.assertRaisesRegex(ValueError,'archive and output'):
                lab.collect(dest/'nested',False,{})
        lab.scan()
        self.assertEqual([w.media_path(m) for m in lab.items.values() if m['available']],[self.media])
        with self.assertRaises(ValueError):
            self.destination(lab,'copy',self.series)

    def test_cached_scan_and_changed_input(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        self.assertEqual(m['subtitle'],'S01E01 · Pilot')
        lab.settings['queue']=[m['id']]
        lab.scan()
        self.probe.assert_called_once()
        self.media.write_bytes(b'changed data')
        lab.scan()
        self.assertFalse(lab.items[str(m['id'])]['available'])
        self.assertFalse(lab.settings['queue'])
        self.assertEqual(self.probe.call_count,2)

    def test_scan_modes_one_shot_scoped_refresh_and_reprobe(self):
        other=w.MEDIA/'Another Movie.mkv'
        other.write_bytes(b'other')
        lab=w.Lab()
        show,movie=sorted(lab.items.values(),key=lambda m:m['type'],reverse=True)
        scope=show['scope']
        lab.settings['queue']=[show['id']]
        def scan(mode=None):
            body=dict(action='scanFolder',folder=str(self.series),rev=lab.rev)
            if mode: body['scanMode']=mode
            lab.request(body)
            self.assertTrue(lab.scanner.acquire(timeout=3))
            lab.scanner.release()
            self.assertEqual(lab.scan_info['message'],'Scan complete')
            return lab.items[str(show['id'])]
        art=lab.art
        paths=[art.cache/name for name in (scope+'.webp','tmdb-'+scope+'.img',
                                           'jf-'+art.config['version']+'-'+scope+'.webp')]
        outside=art.cache/(movie['scope']+'.webp')
        for path in [*paths,outside]:
            art.images.save(path,b'cover')
        for retry in (art.retry,art.tmdb_retry):
            retry.update({scope:123,movie['scope']:456})
        self.probe.reset_mock()
        self.assertNotIn('artRevision',scan())
        self.assertEqual(art.public()['imageCount'],4)
        revision=scan('artwork')['artRevision']
        self.probe.assert_not_called()
        self.assertEqual(art.public()['imageCount'],1)
        self.assertEqual(art.public()['usedBytes'],5)
        self.assertFalse(any(p.exists() for p in paths))
        for retry in (art.retry,art.tmdb_retry):
            self.assertEqual(retry,{movie['scope']:456})
        art.images.save(paths[0],b'frame')
        self.probe.return_value=(101,dict(width=1280,height=720,codec_name='h264'))
        updated=scan('fresh')
        self.probe.assert_called_once_with(self.media)
        self.assertEqual(updated['height'],720)
        self.assertNotEqual(updated['artRevision'],revision)
        self.assertFalse(paths[0].exists())
        self.assertEqual(outside.read_bytes(),b'cover')
        self.assertEqual(scan()['artRevision'],updated['artRevision'])
        self.assertEqual(lab.scan_info['scanMode'],'quick')
        self.probe.assert_called_once()
        self.assertEqual(lab.settings['queue'],[show['id']])
        self.assertEqual(self.media.read_bytes(),b'test')
        with self.assertRaises(ValueError):
            lab.begin_scan(w.MEDIA,scan_mode='all')
        self.assertFalse(lab.scanner.locked())

    def test_cancel_fresh_scan_keeps_index_and_art(self):
        lab=w.Lab()
        original=copy.deepcopy(lab.items)
        path=lab.art.cache/(next(iter(lab.by_scope))+'.webp')
        lab.art.images.save(path,b'cover')
        def cancel(path):
            lab.cancel_scan.set()
            return 99,dict(width=100,height=90,codec_name='h264')
        self.probe.side_effect=cancel
        lab.begin_scan(w.MEDIA,scan_mode='fresh')
        self.assertTrue(lab.scanner.acquire(timeout=3))
        lab.scanner.release()
        self.assertIn('cancelled',lab.scan_info['message'])
        self.assertEqual(lab.items,original)
        self.assertEqual(path.read_bytes(),b'cover')

    def test_job_control_and_validation(self):
        lab=w.Lab()
        i=next(iter(lab.items.values()))['id']
        def save(c):
            lab.request(dict(action='save',settings=c,rev=lab.rev))
        for q in [[i,i],[-1],['../../outside'],[1.25]]:
            with self.assertRaises(ValueError): save(dict(w.initial(),queue=q))
        c=w.initial()
        c['profiles'][0]['min']=9000
        with self.assertRaises(ValueError): save(c)
        rev=lab.rev
        save(dict(w.initial(),queue=[i]))
        with self.assertRaises(ValueError): lab.request(dict(action='start',rev=rev))
        self.assertNotIn('items',lab.snapshot(lab.rev))
        self.assertEqual(w.Lab().settings['queue'],[i])
        self.assertFalse(list(w.OUTPUT.iterdir()))

    def test_candidate_filter_upgrade_and_validation(self):
        lab=w.Lab()
        del lab.settings['codecFilter'],lab.settings['resolutionFilter']
        lab.settings['threshold']=3003
        lab.save()
        lab=w.Lab()
        self.assertEqual(lab.settings['threshold'],3000)
        self.assertEqual(lab.settings['codecFilter'],'')
        self.assertEqual(lab.settings['resolutionFilter'],'')
        for invalid in [dict(threshold=3003),dict(codecFilter='<bad>'),dict(resolutionFilter='unknown')]:
            with self.assertRaises(ValueError):
                lab.request(dict(action='save',rev=lab.rev,settings=dict(lab.settings,**invalid)))
        saved=dict(lab.settings,threshold=3100,codecFilter='H.264',resolutionFilter='1080+')
        lab.request(dict(action='save',rev=lab.rev,settings=saved))
        self.assertEqual(w.Lab().settings,saved)

    def test_library_defaults_upgrade_and_queue(self):
        (w.MEDIA/'Feature.mkv').write_bytes(b'movie')
        lab=w.Lab()
        del lab.settings['defaults']
        lab.save()
        lab=w.Lab()
        tv,movie=sorted(lab.items.values(),key=lambda m:m['type'],reverse=True)
        self.assertEqual(lab.settings['defaults'],{'TV':0,'Movie':1})
        lab.settings['queue']=[tv['id']]
        c=copy.deepcopy(lab.settings)
        c['profiles'].append(dict(c['profiles'][1],base=1,name='Movies QSV',encoder='qsv'))
        c['defaults']={'TV':2,'Movie':5}
        body=dict(action='save',settings=c,rev=lab.rev)
        with self.assertRaisesRegex(ValueError,'Encoder unavailable'):
            lab.request(body)
        lab.hardware={'qsv':dict(available=True)}
        lab.request(body)
        lab=w.Lab()
        self.assertEqual(w.plan(lab.settings,movie)[1]['encoder'],'qsv')
        self.assertEqual(w.plan(lab.settings,tv)[0],0)
        future=dict(tv,id=123)
        self.assertEqual(w.plan(lab.settings,future)[0],2)
        previous=copy.deepcopy(lab.settings)
        del previous['defaults']
        lab.request(dict(action='save',settings=previous,rev=lab.rev))
        self.assertEqual(lab.settings['defaults'],{'TV':2,'Movie':5})
        for invalid in [None,{},dict(TV=True,Movie=1),dict(TV=-1,Movie=1),dict(TV=1,Movie=6)]:
            with self.assertRaises(ValueError):
                w.validate(dict(lab.settings,defaults=invalid),lab.items,None)

    def test_series_and_profile_precedence(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        c=copy.deepcopy(lab.settings)
        c['saved'][m['scope']]=dict(index=2,range=dict(min=1800,max=2100))
        c['ranges'][str(m['id'])]=dict(min=1880,max=2080)
        w.validate(c,lab.items,None)
        idx,p=w.plan(c,m)
        self.assertEqual((idx,p['min'],p['max']),(2,1880,2080))
        self.assertEqual(c['profiles'][2]['min'],1400)

    def test_minimum_target_window(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        c=copy.deepcopy(lab.settings)
        c['ranges'][str(m['id'])]=dict(min=500,max=700)
        c['saved'][m['scope']]=dict(index=0,range=dict(min=900,max=1100))
        c['profiles'].append(dict(c['profiles'][1],base=1,name='Custom',encoder='qsv'))
        for target in [*c['profiles'],c['ranges'][str(m['id'])],c['saved'][m['scope']]['range']]:
            target['max']=target['min']+199
            with self.assertRaisesRegex(ValueError,'200 kbps'):
                lab.request(dict(action='save',settings=c,rev=lab.rev))
            target['max']+=1
            w.validate(c,lab.items,None)
        lab.settings['profiles'][0]['max']=999
        lab.request(dict(action='save',settings=dict(lab.settings,threshold=2000),rev=lab.rev))
        self.assertEqual(lab.settings['profiles'][0]['max'],999)

    def test_auto_season_folders_group_unnumbered_episodes(self):
        root=self.root/'shows'
        show=root/'North Wind (1999)'
        reference=w.classify(show/'Season 1'/'North Wind S01E01.mkv',root,'auto')
        for folder in ('Season 1','Season 01','S01','season_02','Series 3','Specials'):
            video=show/folder/'Unnumbered Pilot.mkv'
            for start in (root,show,video.parent):
                with self.subTest(folder=folder,start=start):
                    item=w.classify(video,start,'auto')
                    self.assertEqual((item['type'],item['title'],item['subtitle']),('TV','North Wind','Unnumbered Pilot'))
                    self.assertEqual(item['scope'],reference['scope'])
                    self.assertEqual(w.classify(video,start,'Movie')['type'],'Movie')

    def test_auto_episode_patterns_without_season_folder(self):
        root=self.root/'shows'
        for code in ('3x08','03X08','Episode 13','Episode_13','Ep.37','ep-37','EP37','S01E02'):
            with self.subTest(code=code):
                path=root/('Example.'+code+'.Pilot.1080p.mkv')
                item=w.classify(path,root,'auto')
                self.assertEqual((item['type'],item['title']),('TV','Example'))
                self.assertEqual(item['subtitle'],code.upper().replace('_',' ')+' · Pilot')
                self.assertEqual(w.classify(path,root,'Movie')['type'],'Movie')
        self.assertEqual(w.classify(root/'Anne'/'Anne-Episode 13.m4v',root,'auto')['title'],'Anne')
        self.assertEqual(w.classify(root/'Show 1x2.mkv',root,'TV')['subtitle'],'1X2')

    def test_auto_does_not_infer_tv_from_partial_matches_or_dimensions(self):
        for name in ('Season 1 Extras/Movie.mkv','Seasonal/Film.mp4','Special Edition/Movie.mkv',
                     'Title.1920x1080.x264.mkv','4x4.mkv','Deep.37.mkv','Episode 13th.mkv','War 3x08bit.mkv'):
            with self.subTest(name=name):
                self.assertEqual(w.classify(w.MEDIA/name,w.MEDIA,'auto')['type'],'Movie')

    def test_folder_types_cached_rescan_and_restart(self):
        (self.series/'Unnumbered Pilot.mkv').write_bytes(b'episode')
        (self.series/'Test 1x02.mkv').write_bytes(b'episode')
        lab=w.Lab()
        def scan(path,kind):
            lab.request(dict(action='scanFolder',folder=str(path),mediaType=kind,rev=lab.rev))
            self.assertTrue(lab.scanner.acquire(timeout=3))
            lab.scanner.release()
        with self.assertRaises(ValueError): scan(w.MEDIA,'Other')
        first=next(m for m in lab.items.values() if m['type']=='TV')
        lab.settings['queue']=[first['id']]
        scan(w.MEDIA,'Movie')
        self.assertEqual({m['type'] for m in lab.items.values()},{'Movie'})
        self.assertEqual(w.plan(lab.settings,lab.items[str(first['id'])])[0],0)
        scan(self.series.parent,'TV')
        self.assertEqual({m['type'] for m in lab.items.values()},{'TV'})
        self.assertEqual({m['title'] for m in lab.items.values()},{'Test'})
        self.assertEqual({m['scope'] for m in lab.items.values()},{first['scope']})
        self.assertIn('Unnumbered Pilot',[m['subtitle'] for m in lab.items.values()])
        lab=w.Lab()
        self.assertEqual(w.folder_type(self.series,lab.scan_types),'TV')
        self.assertEqual({m['type'] for m in lab.items.values()},{'TV'})
        scan(self.series,'auto')
        self.assertEqual({m['type'] for m in lab.items.values()},{'TV'})
        self.assertEqual({m['scope'] for m in lab.items.values()},{first['scope']})
        self.assertEqual(w.folder_type(self.series,lab.scan_types),'auto')
        self.assertEqual(lab.settings['queue'],[first['id']])
        self.assertEqual(w.plan(lab.settings,lab.items[str(first['id'])])[0],0)
        self.assertEqual({w.media_path(m).name for m in lab.items.values()},
                         {self.media.name,'Unnumbered Pilot.mkv','Test 1x02.mkv'})
        empty=self.series/'empty'
        empty.mkdir()
        scan(empty,'Movie')
        self.assertNotIn(str(empty),lab.scan_types)
        self.assertEqual(self.probe.call_count,3)
        self.assertEqual(len(lab.items),3)

    def test_real_progress_lines(self):
        lab=w.Lab()
        lab.active={'log':[]}
        lab.report('@stage Sampling round 1')
        lab.report('@sample 3 6')
        self.assertEqual(lab.active['eta'],'Sample 3/6')
        lab.report('Encoding: task 1 of 2, 45.00 %')
        self.assertEqual(lab.active['stage'],'Subtitle scan')
        lab.report('Encoding: task 2 of 2, 11.00 % (30.02 fps, avg 30.2 fps, ETA 00h04m12s)')
        self.assertEqual(lab.active['stage'],'Encoding')
        self.assertEqual(lab.active['fps'],'30.02 fps')
        self.assertEqual(lab.active['pct'],11)

    def test_interrupted_job_is_requeued_and_only_its_scratch_is_removed(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        job='abc0123456789def'
        d=w.folder(w.JOBS/job)
        for name in ('result.mkv','rftune-211-2.mkv','preview.mkv','pair.webm','.runtime-preset-22.json'):
            (d/name).write_bytes(b'partial')
        (d/'job.log').write_text('Keep diagnostics')
        (d/'unrelated.txt').write_text('Keep me')
        (d/'unrelated.webm').write_bytes(b'Keep me')
        original=w.OUTPUT/'verified.mkv'
        original.write_bytes(b'test')
        lab.active=dict(id=m['id'],profile=lab.settings['profiles'][0],job=job,at=1000,log=[])
        lab.save()
        resumed=w.Lab()
        self.assertEqual(resumed.history[0]['status'],'Interrupted')
        self.assertIsNone(resumed.active)
        self.assertEqual(resumed.settings['queue'],[m['id']])
        self.assertEqual(sorted(p.name for p in d.iterdir()),['job.log','unrelated.txt','unrelated.webm'])
        self.assertEqual(self.media.read_bytes(),b'test')
        self.assertEqual(original.read_bytes(),b'test')
        self.assertEqual(len(w.Lab().history),1)

    def test_published_file_survives_crash_between_link_and_save(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        job='1234567890abcdef'
        d=w.folder(w.JOBS/job)
        (d/'result.mkv').write_bytes(b'verified')
        dest=w.OUTPUT/('File - '+job+'.mkv')
        w.os.link(d/'result.mkv',dest)
        lab.active=dict(id=m['id'],job=job,at=1000,profile=lab.settings['profiles'][0])
        lab.save()
        resumed=w.Lab()
        self.assertEqual(resumed.history[0]['status'],'Completed')
        self.assertFalse(resumed.settings['queue'])
        self.assertEqual(dest.read_bytes(),b'verified')
        self.assertFalse((d/'result.mkv').exists())

    def destination(self,lab,mode,path):
        lab.request(dict(action='destination',mode=mode,folder=str(path),rev=lab.rev))

    def prepared(self,lab):
        m=next(m for m in lab.items.values() if m['available'])
        job='11aa22bb33cc44dd'
        lab.active=a=dict(id=m['id'],profile=lab.settings['profiles'][0],job=job,
                          at=1000,destination=lab.destination.copy(),log=[])
        result=w.folder(w.JOBS/job)/'result.mkv'
        result.write_bytes(b'new')
        return a,m,result

    def test_storage_paths_validation_and_confirmation(self):
        lab=w.Lab()
        self.assertEqual(lab.destination['mode'],'copy')
        archive=w.OUTPUT.parent/'archive'
        link=archive/'link'
        link.symlink_to(self.series)
        for path in (w.LAB,w.MEDIA,self.series,w.OUTPUT,link,archive/'missing',Path('/')):
            with self.assertRaises(ValueError): self.destination(lab,'replace',path)
        self.destination(lab,'replace',archive)
        lab.settings['queue']=[next(iter(lab.items.values()))['id']]
        with self.assertRaisesRegex(ValueError,'Confirm'):
            lab.request(dict(action='start',rev=lab.rev))
        self.assertIsNone(lab.active)
        self.assertEqual(len(lab.settings['queue']),1)
        self.assertEqual(self.media.read_bytes(),b'test')
        with patch.object(w.os,'access',return_value=False):
            with self.assertRaises(ValueError): self.destination(lab,'copy',w.OUTPUT)

    def test_replacement_confirmation_covers_only_current_batch(self):
        (self.series/'Second.mkv').write_bytes(b'second')
        lab=w.Lab()
        self.destination(lab,'replace',lab.destination['archive'])
        first,second=[m['id'] for m in lab.items.values()]
        lab.settings['queue']=[first]
        lab.confirm_destination(dict(action='start',confirmReplacement=True))
        lab.settings['queue']=[second]
        with self.assertRaisesRegex(ValueError,'Confirm the next replacement'):
            lab.start()
        self.assertEqual(lab.settings['queue'],[second])

    def test_nondestructive_copy_and_collision(self):
        lab=w.Lab()
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp).resolve()
            self.destination(lab,'copy',dest)
            a,m,result=self.prepared(lab)
            name=dest/w.output_name(m,a['profile'],a['job'])
            name.write_bytes(b'existing')
            with self.assertRaises(FileExistsError): lab.publish(a,m,result)
            self.assertEqual(name.read_bytes(),b'existing')
            self.assertEqual(self.media.read_bytes(),b'test')
            self.assertFalse(list(dest.glob('*.partial')))

    def test_archive_preserves_library_across_scan_depths(self):
        mount=Path('/mnt/media')
        film=mount/'kids-movies'/'Film (2026)'/'Film.mkv'
        episode=mount/'shows'/'Series'/'Season 1'/'Episode.mkv'
        with patch.object(w,'DEFAULT_FOLDER',mount):
            for src in (film,episode):
                for scan in (mount,mount/src.relative_to(mount).parts[0],src.parent):
                    m=dict(root=str(scan),path=str(src.relative_to(scan)))
                    self.assertEqual(w.archive_relative(m),src.relative_to(mount))
            other=dict(root='/mnt/media-extra/movies',path='Film.mkv')
            self.assertEqual(w.archive_relative(other),Path('movies/Film.mkv'))
        with patch.object(w,'DEFAULT_FOLDER',None):
            self.assertEqual(w.archive_relative(other),Path('movies/Film.mkv'))

    def test_external_archive_keeps_category_during_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            mount=Path(tmp).resolve()
            category=mount/'kids-movies'
            src=category/'Film'/'Movie.mkv'
            src.parent.mkdir(parents=True)
            src.write_bytes(b'original')
            with patch.object(w,'DEFAULT_FOLDER',mount):
                lab=w.Lab()
                archive=Path(lab.destination['archive'])
                self.destination(lab,'replace',archive)
                a,_,result=self.prepared(lab)
                m=w.media_entry(src,w.stamp(src,category),category)
                a['id']=m['id']
                lab.items[str(m['id'])]=m
                detail=lab.publish(a,m,result)
                expected=archive/'kids-movies'/'Film'/'Movie.mkv'
                self.assertEqual(expected.read_bytes(),b'original')
                self.assertEqual(src.read_bytes(),b'new')
                self.assertIn(str(expected),detail)

    def test_archive_collision_and_recovery_after_replace(self):
        lab=w.Lab()
        archive=Path(lab.destination['archive'])
        self.destination(lab,'replace',archive)
        old=archive/self.media.relative_to(w.MEDIA)
        old.parent.mkdir(parents=True)
        old.write_bytes(b'already archived')
        a,m,result=self.prepared(lab)
        lab.publish(a,m,result)
        saved=Path(a['publication']['archive'])
        self.assertEqual(saved.read_bytes(),b'test')
        self.assertEqual(old.read_bytes(),b'already archived')
        self.assertEqual(self.media.read_bytes(),b'new')
        # The process stops between publication and writing History.
        resumed=w.Lab()
        self.assertEqual(resumed.history[0]['status'],'Completed')
        self.assertIn(str(saved),resumed.history[0]['detail'])
        self.assertEqual(resumed.settings['queue'],[])
        self.assertEqual(resumed.destination,lab.destination)

    def test_archive_failure_keeps_original_and_cleans_staging(self):
        lab=w.Lab()
        archive=Path(lab.destination['archive'])
        self.destination(lab,'replace',archive)
        a,m,result=self.prepared(lab)
        with patch.object(w.delivery,'install_new',side_effect=OSError('Archive unavailable')):
            with self.assertRaises(OSError): lab.publish(a,m,result)
        self.assertEqual(self.media.read_bytes(),b'test')
        self.assertFalse(list(self.root.rglob('*.partial')))
        self.assertFalse(list(archive.rglob('*.mkv')))

    def test_smb_timestamp_change_requires_identical_archived_bytes(self):
        lab=w.Lab()
        self.destination(lab,'replace',lab.destination['archive'])
        a,m,result=self.prepared(lab)
        install=w.delivery.install_new
        def changed_time(stage,dest):
            install(stage,dest)
            w.os.utime(dest,(1000,1000))
        with patch.object(w.delivery,'install_new',side_effect=changed_time):
            lab.publish(a,m,result)
        archive=Path(a['publication']['archive'])
        self.assertEqual(archive.read_bytes(),b'test')
        self.assertEqual(self.media.read_bytes(),b'new')
        archive.write_bytes(b'evil')
        w.os.utime(archive,(2000,2000))
        self.assertFalse(w.delivery.verified(archive,a['publication'],'archive'))

    def test_replacement_failure_leaves_both_original_and_archive(self):
        lab=w.Lab()
        archive=Path(lab.destination['archive'])
        self.destination(lab,'replace',archive)
        a,m,result=self.prepared(lab)
        replace=w.os.replace
        def fail_swap(src,dst):
            if dst==self.media: raise PermissionError('Read-only share')
            return replace(src,dst)
        with patch.object(w.os,'replace',side_effect=fail_swap):
            with self.assertRaises(PermissionError): lab.publish(a,m,result)
        self.assertEqual(self.media.read_bytes(),b'test')
        self.assertEqual(Path(a['publication']['archive']).read_bytes(),b'test')
        self.assertFalse(list(self.root.rglob('*.partial')))

    def test_changed_source_and_larger_result_are_never_replaced(self):
        lab=w.Lab()
        self.destination(lab,'replace',lab.destination['archive'])
        a,m,result=self.prepared(lab)
        result.write_bytes(b'too big')
        with self.assertRaisesRegex(ValueError,'not smaller'): lab.publish(a,m,result)
        self.assertEqual(self.media.read_bytes(),b'test')
        result.write_bytes(b'new')
        install=w.delivery.install_new
        def change_source(stage,dest):
            install(stage,dest)
            self.media.write_bytes(b'source changed')
        with patch.object(w.delivery,'install_new',side_effect=change_source):
            with self.assertRaisesRegex(ValueError,'Source changed'): lab.publish(a,m,result)
        self.assertEqual(self.media.read_bytes(),b'source changed')
        self.assertFalse(list(self.root.rglob('*.partial')))

    def test_non_mkv_publication_never_clobbers_existing_sibling(self):
        mp4=self.media.with_suffix('.mp4')
        self.media.rename(mp4)
        lab=w.Lab()
        self.destination(lab,'replace',lab.destination['archive'])
        a,m,result=self.prepared(lab)
        self.media.write_bytes(b'untouched sibling')
        with self.assertRaisesRegex(ValueError,'already exists'): lab.publish(a,m,result)
        self.assertEqual(self.media.read_bytes(),b'untouched sibling')
        self.assertEqual(mp4.read_bytes(),b'test')
        self.media.unlink()
        lab.publish(a,m,result)
        self.assertEqual(self.media.read_bytes(),b'new')
        self.assertFalse(mp4.exists())
        self.assertEqual(Path(a['publication']['archive']).read_bytes(),b'test')

    def test_interrupted_publication_only_removes_owned_staging(self):
        lab=w.Lab()
        self.destination(lab,'replace',lab.destination['archive'])
        a,m,result=self.prepared(lab)
        stage=self.series/f".jt-{a['job']}-output.partial"
        stage.write_bytes(b'partial')
        other=self.series/'.jt-other-output.partial'
        other.write_bytes(b'unrelated')
        a['publication']=dict(output=str(self.media),outputStage=w.delivery.identity(stage))
        lab.save()
        resumed=w.Lab()
        self.assertEqual(resumed.history[0]['status'],'Interrupted')
        self.assertFalse(stage.exists())
        self.assertEqual(other.read_bytes(),b'unrelated')
        self.assertEqual(self.media.read_bytes(),b'test')
        self.assertEqual(resumed.settings['queue'],[m['id']])

    def test_log_limits_and_history(self):
        lab=w.Lab()
        for i in range(101):
            job=f'{i:016x}'
            lab.history.append(dict(job=job))
            (w.folder(w.JOBS/job)/'job.log').write_text('abc')
        lab.save()
        (w.JOBS/lab.history[0]['job']/'job.log').write_bytes(b'x'*(w.LOG_LIMIT+500))
        w.maintain(lab.history,None)
        self.assertEqual(len(lab.history),100)
        logs=list(w.JOBS.glob('*/job.log'))
        self.assertEqual(len(logs),20)
        self.assertLessEqual(max(f.stat().st_size for f in logs),8*1024*1024)

    def test_playback_warnings_survive_completion_and_log_rotation(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        job=dict(id=m['id'],job='a'*16,profile=lab.settings['profiles'][0],
                 at=0,log=[],worker='worker-01')
        lab.report('@stage Sampling round 1',job)
        lab.report('@sample 1 6 25 30',job)
        lab.report('Encoding: task 1 of 1, 60.00 %',job)
        lab.report('x265 [error]: unable to set thread affinity for NUMA node mask',job)
        self.assertFalse(job['playback'])
        lab.report('[h264 @ 0x1] error while decoding MB 3 4',job)
        lab.report('@stage Encode',job)
        lab.report('Encoding: task 1 of 1, 40.00 %',job)
        lab.report('[ac3 @ 0x1] [error] error decoding the audio block',job)
        lab.report('Encoding: task 1 of 1, 41.50 %',job)
        lab.report('[aist#0:1/ac3 @ 0xabc] [warning] corrupt decoded frame',job)
        lab.report('Encoding: task 1 of 1, 83.25 %',job)
        lab.report('Non-monotonous DTS in output stream 0:1',job)
        lab.report('Non-monotonic DTS in output stream 0:1',job)
        for _ in range(40): lab.report('ordinary log line',job)
        lab.history=[w.record(job,'Completed','output.mkv')]
        lab.save()
        h=w.Lab().history[0]
        self.assertEqual(h['status'],'Completed')
        self.assertEqual(h['playback']['windows'],[
            dict(kind='video',start=None,end=None),
            dict(kind='audio',start=40,end=41.5),
            dict(kind='timing',start=83.25,end=83.25)])

    def test_review_retained_log_and_recheck_archived_original(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        job='b'*16
        path=Path(lab.destination['archive'])/w.archive_relative(m)
        path.parent.mkdir(parents=True)
        path.write_bytes(self.media.read_bytes())
        lab.history=[dict(job=job,id=m['id'],status='Completed',
                          detail='output.mkv · Original archived at '+str(path))]
        (w.folder(w.JOBS/job)/'job.log').write_text('@stage Encode\n[ac3 @ 0x1] error decoding the audio block\n')
        lab.save()
        lab=w.Lab()
        h=lab.history[0]
        self.assertEqual(h['playback']['windows'],[dict(kind='audio',start=None,end=None)])
        result=dict(windows=[dict(kind='audio',start=2,end=3)])
        with patch.object(w.playback,'locate',return_value=result) as locate:
            with patch.object(w.threading.Thread,'start',lambda t:t.run()):
                lab.request(dict(action='checkPlayback',rev=lab.rev,job=job,path='/not/allowed'))
            locate.assert_called_once_with(path,{'audio'})
            self.assertEqual(w.Lab().history[0]['originalCheck'],result)
            path.unlink()
            path.symlink_to(self.media)
            lab.check_original(h,m,Path(lab.destination['archive']))
            self.assertTrue(h['originalCheck']['failed'])
            self.assertEqual(locate.call_count,1)
            self.assertTrue(h['playback']['windows'])
            self.assertIsNone(lab.checking_playback)

    def test_review_clips_use_only_completed_job_paths_and_warning_times(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        archive=Path(lab.destination['archive'])/w.archive_relative(m)
        archive.parent.mkdir(parents=True)
        archive.write_bytes(self.media.read_bytes())
        h=dict(job='a'*16,id=m['id'],status='Completed',out=4e-9,
               detail=f'{self.media} · Original archived at {archive}',
               playback=dict(windows=[dict(start=1049),dict(start=None)]),
               originalCheck=dict(windows=[dict(start=1052)]))
        lab.history=[h]
        body=dict(job=h['job'],report='playback',index=0,copy='encoded',path='/tmp/ignored',seconds=123)
        with patch.object(w.playback,'review_clip',return_value=b'clip') as clip:
            self.assertEqual(lab.review_clip(body),b'clip')
            clip.assert_called_once_with(self.media,1049)
            lab.review_clip(dict(body,copy='original',report='originalCheck'))
            clip.assert_called_with(archive,1052)
            for change in [dict(index=-1),dict(index=1),dict(report='log'),dict(copy='other')]:
                with self.assertRaises(ValueError):
                    lab.review_clip(dict(body,**change))
            archive.unlink()
            with self.assertRaises(OSError):
                lab.review_clip(dict(body,copy='original'))
            lab.review_clip(body)
            h['status']='Failed'
            with self.assertRaises(ValueError):
                lab.review_clip(body)
            self.assertEqual(clip.call_count,3)

    def test_playback_summary_is_bounded(self):
        report={}
        for i in range(1000):
            w.playback.observe(report,'[hevc @ 0xff] Invalid NAL unit size',i*10)
        self.assertEqual(len(report['windows']),w.playback.LIMIT)
        self.assertTrue(report['truncated'])

    def test_rf_progress(self):
        lab=w.Lab()
        lab.active=dict(log=[],rounds=[],profile=lab.settings['profiles'][0])
        lab.report('@stage Sampling round 2')
        lab.report('@sample 4 6 27.5 30')
        lab.report('Encoding: task 1 of 1, 50.00 % (30.02 fps, avg 29.7 fps, ETA 00h00m10s)')
        self.assertEqual(lab.active['stage'],'Sampling round 2')
        self.assertAlmostEqual(lab.active['pct'],100*3.5/6)
        self.assertEqual(lab.active['samplePct'],50)
        self.assertEqual(lab.active['average'],29.7)
        lab.report('@measured 27.5 1060')
        self.assertEqual(lab.active['rounds'],[dict(rf=27.5,kbps=1060)])
        lab.report('@stage Encode')
        self.assertIsNone(lab.active['sample'])

    def test_nested_folders_and_overlapping_scans(self):
        lab=w.Lab()
        first=next(iter(lab.items.values()))
        lab.settings['queue']=[first['id']]
        with tempfile.TemporaryDirectory() as tmp:
            mount=Path(tmp).resolve()
            shows=mount/'Shows & TV'
            season=shows/'Test'/'Season 1'
            season.mkdir(parents=True)
            video=season/self.media.name
            video.write_bytes(b'network')
            (mount/'handbrake').mkdir()
            (mount/'.hidden').mkdir()
            (mount/'link').symlink_to(shows)
            (season/'link.mkv').symlink_to(self.media)
            (shows/'unrelated.mkv').write_bytes(b'other')
            self.assertEqual(w.browse_folders(str(mount))['folders'],['Shows & TV'])
            self.assertEqual(w.browse_folders(str(season))['parent'],str(season.parent))
            for path in ('/', 'relative',mount/'link',mount/'.hidden',shows/'..',w.LAB,w.OUTPUT,video,'/proc'):
                with self.assertRaises(ValueError): lab.request(dict(action='scanFolder',folder=str(path),rev=lab.rev))
            def scan(path):
                lab.request(dict(rev=lab.rev,action='scanFolder',folder=str(path)))
                self.assertTrue(lab.scanner.acquire(timeout=3))
                lab.scanner.release()
                self.assertEqual(lab.scan_info['message'],'Scan complete')
            scan(season)
            self.assertEqual(lab.scan_info['found'],1)
            item=next(m for m in lab.items.values() if m.get('root'))
            self.assertEqual(w.media_path(item),video)
            self.assertEqual(item['title'],'Test')
            self.assertNotEqual(item['scope'],first['scope'])
            lab.settings['queue'].append(item['id'])
            scan(shows)
            scan(season)
            self.assertEqual(self.probe.call_count,3)
            restored=w.Lab()
            self.assertEqual(restored.recent,[str(season),str(shows)])
            self.assertEqual(sum(m['available'] for m in restored.items.values()),3)
            self.assertEqual(restored.settings['queue'],[first['id'],item['id']])
            self.assertEqual(video.read_bytes(),b'network')

    def test_log_access_and_tail(self):
        lab=w.Lab()
        job='1'*16
        path=w.folder(w.JOBS/job)/'job.log'
        with path.open('x+b') as log:
            w.log_line(log,'Setup')
            for _ in range(2050): w.log_line(log,'x'*4096)
            w.log_line(log,'[error] Hardware initialization failed')
        with self.assertRaises(ValueError): lab.job_log(job)
        lab.active=dict(job=job)
        data=lab.job_log(job)
        self.assertTrue(data['partial'])
        self.assertIn('Hardware initialization failed',data['text'])
        self.assertNotIn('text',lab.job_log(job,data['version']))
        self.assertLessEqual(path.stat().st_size,8*1024*1024)
        self.assertTrue(lab.job_log(job,download=True).startswith(b'Setup'))
        with self.assertRaises(ValueError): lab.job_log('../jellyfin.json')
        path.unlink()
        path.symlink_to(self.media)
        with self.assertRaises(ValueError): lab.job_log(job)

    def test_gpu_profiles_and_output_validation(self):
        lab=w.Lab()
        c=w.initial()
        p=c['profiles'][0]
        p.update(encoder='qsv',rf=36)
        w.validate(c,{},None)
        with self.assertRaises(ValueError): lab.require_encoder(p)
        with self.assertRaises(ValueError):
            w.verify_video(p,dict(codec_name='hevc',profile='Main',pix_fmt='yuv420p',height=720,width=1280))
        p.update(height=1080)
        with self.assertRaises(ValueError): w.validate(c,{},None)
        p.update(height=720,rf=27.5)
        with self.assertRaises(ValueError): w.validate(c,{},None)
        p.update(encoder='x264')
        w.verify_video(p,dict(codec_name='h264',profile='High',pix_fmt='yuv420p',height=720,width=1280))

    def test_quality_modes_and_no_hardware_h264(self):
        for kind,flag in [('x265','-crf'),('x264','-crf'),('qsv','-global_quality'),('radeon','-qp'),('nvenc','-cq')]:
            init,opts=w.encoders.video(kind,'/dev/dri/renderD128',26)
            self.assertIn(flag,opts)
            self.assertNotIn('cbr',[str(x).lower() for x in opts])
            if kind in w.encoders.HARDWARE:
                self.assertIn('main10',opts)
                with self.assertRaises(ValueError):
                    w.encoders.video(kind,'/dev/dri/renderD128',26,height=1080)

    def test_delivery_fchmod_permission_error_suppressed(self):
        src=self.root/'src.mkv'
        src.write_bytes(b'hello-world')
        dst=self.root/'dst.partial'
        with dst.open('x+b') as stream, patch('os.fchmod',side_effect=PermissionError('SMB mount')):
            digest=w.delivery.copy_checked(src,stream,src.stat())
        self.assertEqual(len(digest),64)

    def test_subtitles_filters_bcp47_and_unsupported_codecs(self):
        streams=[
            dict(index=2,codec_name='subrip',tags=dict(language='en-US',title='English'),disposition=dict(forced=0)),
            dict(index=3,codec_name='eia_608',tags=dict(language='eng'),disposition=dict(forced=0)),
            dict(index=4,codec_name='dvb_teletext',tags=dict(language='eng'),disposition=dict(forced=0)),
            dict(index=5,codec_name='ass',tags=dict(language='fra'),disposition=dict(forced=0)),
        ]
        out=json.dumps(dict(streams=streams)).encode()
        with patch('subprocess.run',return_value=unittest.mock.Mock(stdout=out)):
            args=w.encoders.subtitles('dummy.mkv')
        self.assertEqual(args,[
            '-map','0:2','-c:s:0','copy','-disposition:s:0','-default',
            '-map','0:3','-c:s:1','srt','-disposition:s:1','-default',
        ])

    def test_playback_ad_detection_case_sensitive(self):
        tracks=w.playback.audio_tracks([
            dict(codec_type='audio',codec_name='aac',channels=2,tags=dict(language='eng',title='Ad Astra 5.1'),disposition={}),
            dict(codec_type='audio',codec_name='aac',channels=2,tags=dict(language='eng',title='English (AD)'),disposition={}),
        ])
        self.assertEqual([t['kind'] for t in tracks],['Unknown','Descriptive'])

    def test_prune_stale_items_and_corrupt_state_recovery(self):
        lab=w.Lab()
        m=next(iter(lab.items.values()))
        key=str(m['id'])
        lab.studio.checks[key]=dict(windows=[],depth='metadata')
        m['available']=False
        m['unavailableAt']=w.time.time()-8*86400
        self.assertEqual(lab.prune_stale(),1)
        self.assertNotIn(key,lab.items)
        self.assertNotIn(key,lab.studio.checks)
        w.STATE.write_text('{not valid json')
        recovered=w.Lab()
        self.assertTrue(w.STATE.with_suffix('.corrupt').exists())
        self.assertIsInstance(recovered.items,dict)
