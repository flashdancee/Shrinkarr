import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import worker as w
import replacements as r


class ReplacementTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        paths=patch.multiple(w,ROOT=root,MEDIA=root/'media',DEFAULT_FOLDER=root/'media',
                             LAB=root/'.lab',OUTPUT=root/'output',JOBS=root/'.lab/jobs',STATE=root/'.lab/state')
        paths.start()
        self.addCleanup(paths.stop)
        self.lab=lab=w.Lab()
        self.path=w.MEDIA/'Series'/'Season 2'/'Series.S02E01.WEB-A.mkv'
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'encode')
        self.m=lab.items['1']=dict(id=1,path=str(self.path.relative_to(w.MEDIA)),type='TV')
        self.archive=Path(lab.destination['archive'])/w.archive_relative(self.m)
        self.archive.parent.mkdir(parents=True)
        self.archive.write_bytes(b'original')
        self.job='a'*16
        self.h=dict(id=1,job=self.job,playback=dict(windows=[dict(start=3)]),
                    status='Completed',detail=f'{self.path} · Original archived at {self.archive}',out=6e-9)
        lab.history=[self.h]
        self.service=lab.replacements
        self.service.config={'Sonarr':{'url':'http://sonarr','key':'testkey1'},'Radarr':{'url':'http://radarr','key':'testkey2'}}
        self.f=dict(id=5,relativePath='Season 2/'+self.path.name,quality=dict(quality=dict(id=3,name='WEB')),customFormatScore=10)
        self.release=dict(guid='secret-guid',indexerId=42,title='Series.S02E01.WEB-B',mappedSeriesId=2,
                          mappedSeasonNumber=2,mappedEpisodeNumbers=[1],quality=self.f['quality'],
                          customFormatScore=10,rejected=True,rejections=['Existing file on disk meets quality cutoff: WEB'])
        self.responses={'series':[dict(id=2,title='Series',path='/tv/Series')],
                        'episodefile':[self.f],'episode':[dict(id=7,episodeFileId=5,seasonNumber=2,episodeNumber=1)],
                        'release':[self.release],'system/status':dict(appName='Sonarr',version='4')}
        self.sent=[]
        def fake(config,route,params=None,payload=None):
            if payload:
                self.assertEqual(Path(self.h['replacement']['backup']).read_bytes(),b'encode')
                self.sent.append(payload)
                return
            return self.responses[route]
        mock=patch.object(r,'api',side_effect=fake)
        self.api=mock.start()
        self.addCleanup(mock.stop)

    def request(self,action,**kwargs):
        return self.service.request(self.lab,dict(job=self.job,action=action,**kwargs))

    def test_search_confirm_and_duplicate(self):
        result=self.request('search')
        self.assertNotIn('secret-guid',json.dumps(result))
        self.assertFalse(Path(result['backup']).exists())
        self.assertFalse(self.sent)
        token=result['choices'][0]['token']
        with self.assertRaises(r.Problem): self.request('grab',token=token)
        with self.assertRaises(r.Problem): self.request('grab',token='unknown',confirm=True)
        self.h['cleared']=True
        self.request('grab',token=token,confirm=True,guid='ignored')
        self.assertNotIn('cleared',self.h)
        self.assertEqual(self.sent,[dict(episodeId=7,guid='secret-guid',indexerId=42)])
        self.assertEqual(self.path.read_bytes(),b'encode')
        self.assertEqual(self.archive.read_bytes(),b'original')
        self.assertEqual(json.loads(w.STATE.read_text())['history'][0]['replacement']['status'],'Requested')
        with self.assertRaises(r.Problem): self.request('grab',token=token,confirm=True)

    def test_movie(self):
        self.m['type']='Movie'
        self.responses['movie']=[dict(id=17,title='Movie',path='/movies/Series',year=2025,movieFile=self.f)]
        self.release.update(mappedMovieId=17,approved=True,rejected=False,rejections=[])
        result=self.request('search')
        self.assertEqual(result['service'],'Radarr')
        self.request('grab',token=result['choices'][0]['token'],confirm=True)
        self.assertEqual(self.sent[0]['movieId'],17)

    def test_no_unsafe_alternatives(self):
        self.responses['release']=[dict(self.release,**change) for change in [
            dict(mappedEpisodeNumbers=[2]),dict(mappedSeriesId=3),dict(fullSeason=True),
            dict(title=self.path.stem),dict(customFormatScore=0),dict(temporarilyRejected=True),
            dict(quality=dict(quality=dict(id=1))),dict(rejections=['Blocklisted'])]]
        self.assertEqual(self.request('search')['choices'],[])
        self.responses['episode']*=2
        with self.assertRaises(r.Problem): self.request('search')
        self.assertFalse(self.sent)

    def test_changed_file_and_failed_copy_block_download(self):
        token=self.request('search')['choices'][0]['token']
        with patch.object(r.delivery,'copy_checked',side_effect=OSError):
            with self.assertRaises(r.Problem): self.request('grab',token=token,confirm=True)
        token=self.request('search')['choices'][0]['token']
        self.path.write_bytes(b'changed')
        with self.assertRaises(r.Problem): self.request('grab',token=token,confirm=True)
        self.assertFalse(self.sent)
        self.assertEqual(list(self.archive.parent.iterdir()),[self.archive])

    def test_private_key_stays_bound_to_url(self):
        result=self.request('save',service='Sonarr',key='newsecret',url='http://sonarr')
        self.assertNotIn('newsecret',json.dumps(result))
        self.assertEqual(self.service.file.stat().st_mode&0o777,0o600)
        with self.assertRaises(r.Problem):
            self.request('test',service='Sonarr',key='',url='http://other')
        self.assertEqual(self.api.call_count,1)
        self.request('disconnect',service='Sonarr')
        self.assertNotIn('Sonarr',r.Replacements(w.LAB).public())

    def test_source_diversity_keeps_manager_rules(self):
        self.f['quality']['quality']['name']='HDTV-1080p'
        def alternative(label,weight):
            return dict(self.release,title='Series.S02E01.'+label,releaseWeight=weight,approved=True,
                        rejected=False,rejections=[],quality=dict(quality=dict(name=label,id=6)))
        self.responses['release']=[alternative('HDTV',1),alternative('WEBRip',4),
                                   alternative('WEB-DL',10),dict(alternative('WEB-DL',0),fullSeason=True)]
        result=self.request('search')
        self.assertEqual(result['source'],'HDTV')
        self.assertEqual([x['source'] for x in result['choices']],['WEB-DL','WEBRip','HDTV'])
        self.assertFalse(result['choices'][-1]['diverse'])
        self.assertEqual(r.source_rank('WEB-DL','WEBRip'),2)
        self.assertEqual(r.source_rank('Unknown','HDTV'),1)

    def test_verify_after_import_and_retry_another_release(self):
        self.m['size']=8e-9
        token=self.request('search')['choices'][0]['token']
        self.request('grab',token=token,confirm=True)
        req=self.h['replacement']
        self.responses['episode/7']=dict(episodeFileId=5)
        self.service.verify(self.lab,self.h)
        self.assertEqual(req['status'],'Waiting for import')
        new=self.path.with_name(self.release['title']+'.mkv')
        new.write_bytes(b'new file')
        self.responses['episode/7']['episodeFileId']=6
        self.responses['episodefile/6']=self.f
        self.responses['episode'][0]['episodeFileId']=6
        self.f.update(id=6,size=8,relativePath='Season 2/'+new.name)
        warnings=[dict(start=3,end=3,kinds=['audio'],covered=True)]
        with patch.object(r.playback,'check_windows',return_value=(warnings,False)),patch.object(r.playback,'audio_digest',return_value='f'*64):
            self.service.verify(self.lab,self.h)
        self.assertEqual(req['status'],'Playback errors detected')
        self.assertTrue(req['result']['identical'])
        self.assertEqual(self.request('search')['choices'],[])
        self.responses['release']=[dict(self.release,title='different')]
        result=self.request('search')
        self.assertNotEqual(result['backup'],req['backup'])
        self.assertEqual(len(self.sent),1)
        self.assertEqual(json.loads(w.STATE.read_text())['history'][0]['replacement']['result']['file'],new.name)

    def test_legacy_import_needs_exact_release(self):
        self.f['size']=6
        req=dict(service='Sonarr',title='not a match')
        self.assertIsNone(r.imported_file({},req,self.path))
        req['title']=self.path.stem
        self.assertEqual(r.imported_file({},req,self.path)[0],self.path)

    def test_check_windows_merges_and_handles_incomplete(self):
        h=dict(playback=dict(windows=[dict(start=12),dict(start=None)]),
               originalCheck=dict(windows=[dict(start=15)]))
        with patch.object(r.subprocess,'run') as run:
            run.return_value.stdout='frame=200\nout_time_us=18000000\n'
            run.return_value.stderr='[ac3] error decoding the audio block'
            run.return_value.returncode=0
            windows,partial=r.playback.check_windows(self.path,h)
            self.assertTrue(partial)
            self.assertEqual(windows,[dict(start=12,end=15,covered=True,kinds=['audio'])])
            self.assertEqual(run.call_count,1)

    def test_recheck_resolves_untimed_encoder_warning_without_download(self):
        self.h['playback']=dict(windows=[dict(kind='video',start=None,end=None)])
        self.h['originalCheck']=dict(windows=[dict(kind='video',start=.751,end=.959)])
        new=self.path.with_name('Imported.mkv')
        new.write_bytes(b'imported')
        req=self.h['replacement']=dict(status='Check incomplete',title='Imported',service='Sonarr',
            result=dict(file=new.name,signature=w.stamp(new)[:4],windows=[],identical=False,
                        importedHash='a'*64,incomplete=True))
        self.service.config.clear()
        self.request('recheck')
        self.assertEqual(req['status'],'Verifying')
        with self.assertRaises(r.Problem): self.request('recheck')
        with self.assertRaises(r.Problem): self.request('search')
        with patch.object(r.subprocess,'run') as run:
            run.return_value.stdout='frame=210\nout_time_us=8900000\n'
            run.return_value.stderr=''
            run.return_value.returncode=0
            self.service.verify(self.lab,self.h)
            self.assertEqual(run.call_count,1)
            self.assertIn(str(new),run.call_args.args[0])
        self.api.assert_not_called()
        self.assertEqual(req['status'],'No errors detected at checked times')
        self.assertEqual(req['result']['importedHash'],'a'*64)
        self.assertFalse(req['result']['incomplete'])
        self.assertEqual(req['result']['windows'],[dict(start=.751,end=.959,kinds=[],covered=True)])
        with self.assertRaises(r.Problem): self.request('recheck')

    def test_recheck_preserves_previous_result_if_file_changes(self):
        result=dict(file=self.path.name,signature=w.stamp(self.path)[:4],windows=[],incomplete=True,identical=False)
        req=self.h['replacement']=dict(status='Check incomplete',result=result,title='Imported')
        self.request('recheck')
        self.path.write_bytes(b'changed')
        with patch.object(r.playback,'check_windows') as check:
            self.service.verify(self.lab,self.h)
            check.assert_not_called()
        self.assertEqual(req['status'],'Recheck failed')
        self.assertIs(req['result'],result)
        self.api.assert_not_called()

    def test_unresolved_warnings_and_failed_decodes_stay_incomplete(self):
        unknown=dict(kind='video',start=None)
        timed=dict(kind='video',start=0)
        h=dict(playback=dict(windows=[unknown]))
        with patch.object(r.subprocess,'run') as run:
            run.return_value.stdout='frame=200\nout_time_us=8000000\n'
            run.return_value.stderr=''
            run.return_value.returncode=0
            for report in (dict(windows=[dict(kind='audio',start=0)]),dict(windows=[timed,unknown]),
                           dict(windows=[timed],truncated=True),dict(failed=True),{}):
                h['originalCheck']=report
                self.assertTrue(r.playback.check_windows(self.path,h)[1])
            h['originalCheck']=dict(windows=[timed])
            self.assertFalse(r.playback.check_windows(self.path,h)[1])
            for rc,stderr in [(1,''),(0,'[error] unexpected failure')]:
                run.return_value.returncode=rc
                run.return_value.stderr=stderr
                windows,partial=r.playback.check_windows(self.path,h)
                self.assertTrue(partial)
                self.assertFalse(windows[0]['covered'])

    def test_movie_import_with_different_audio(self):
        self.m.update(type='Movie',size=8e-9)
        self.f.update(size=6)
        self.responses['movie']=[dict(id=17,title='Movie',path='/movies/Series',year=2025,movieFile=self.f)]
        self.responses['movie/17']=self.responses['movie'][0]
        req=self.h['replacement']=dict(service='Radarr',target=dict(movieId=17,oldId=3),status='Requested',title='Movie')
        with patch.object(r.playback,'check_windows',return_value=([dict(start=3,end=3,kinds=[],covered=True)],False)),patch.object(r.playback,'audio_digest',side_effect=['a'*64,'b'*64]):
            self.service.verify(self.lab,self.h)
        self.assertFalse(req['result']['identical'])
        self.assertEqual(req['status'],'No errors detected at checked times')

    def test_audio_only_health_finding_and_replacement(self):
        self.m.update(signature=w.stamp(self.path),available=True,audioStatus='only',size=6e-9,
                      scope='sample',title='Series',min=30)
        self.job=self.lab.studio.health_job('1')
        self.h=self.lab.history[0]
        self.assertEqual(self.h['playback']['windows'],[])
        self.responses['release'].insert(0,dict(self.release,title='Series.S02E01.With.Audio.Description',guid='alternate'))
        choices=self.request('search')['choices']
        self.assertEqual([c['descriptive'] for c in choices],[False,True])
        self.assertEqual(self.sent,[])
        self.request('grab',token=choices[0]['token'],confirm=True)
        req=self.h['replacement']
        new=self.path.with_name('new.mkv')
        new.write_bytes(b'new')
        with patch.object(r,'imported_file',return_value=(new,'WEB-DL')),patch.object(r.playback,'audio_digest',return_value=None),patch.object(r.playback,'check_windows') as check:
            for status,expected in [('only','Descriptive audio only'),('unknown','Audio type unconfirmed'),('standard','Standard English audio detected')]:
                req.pop('result',None)
                with patch.object(w,'probe',return_value=(30,dict(audioStatus=status))):
                    self.service.verify(self.lab,self.h)
                self.assertEqual(req['status'],expected)
                self.assertEqual(req['result']['incomplete'],status=='unknown')
            check.assert_not_called()
        self.assertEqual(len(self.sent),1)
