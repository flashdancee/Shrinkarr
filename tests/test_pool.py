import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

import agent
import encoders
import pool
import resources
import tuning
import worker as w


class DistributedTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=r=Path(temp.name)
        patcher=patch.multiple(w,ROOT=r,MEDIA=r/'test-media',OUTPUT=r/'output',LAB=r/'.lab',
                               JOBS=r/'.lab/jobs',STATE=r/'.lab/queue.json',DEFAULT_FOLDER=r/'test-media')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.lab=lab=w.Lab()
        self.pool=lab.pool
        self.key=self.pool.configure(dict(action='add',name='Second'))['token']
        self.wid=self.pool.auth(self.key)
        self.session='1'*32
        self.poll()

    def poll(self,**changes):
        msg=dict(session=self.session,version=pool.VERSION,codecs=['qsv','x265'])
        msg.update(changes)
        return self.pool.poll(self.wid,msg,'10.42.0.11')['action']

    def test_revocation_secret_and_version(self):
        self.assertNotIn(self.key,self.pool.path.read_text())
        self.assertNotIn(self.key,json.dumps(self.lab.snapshot()))
        self.assertNotIn('"hash"',json.dumps(self.pool.public()))
        self.assertEqual(self.pool.path.stat().st_mode&0o777,0o600)
        self.assertEqual(self.poll(session='2'*32),'duplicate')
        self.assertEqual(self.poll(version=99),'upgrade')
        self.assertFalse(self.pool.eligible('qsv'))
        self.pool.configure(dict(action='remove',id=self.wid))
        with self.assertRaises(PermissionError):self.pool.auth(self.key)

    def test_agent_reports_software_separately_from_protocol(self):
        client=agent.Agent.__new__(agent.Agent)
        client.session=self.session
        client.storage=Mock()
        client.storage.inspect.return_value=None
        client.codecs=['x265']
        client.cleaned=None
        client.send=lambda body,headers:self.pool.poll(self.wid,json.loads(body),'10.42.0.11')
        with patch.object(agent,'REVISION','a'*40), patch.object(agent,'metrics',return_value={}):
            self.assertEqual(client.poll()['action'],'idle')
        public=self.pool.public()
        node=public['workers'][0]
        self.assertEqual(node['software'],public['software'])
        self.assertEqual(node['revision'],'a'*40)
        self.assertEqual(node['version'],public['version'])
        self.assertEqual(self.poll(software='0.5.9',revision='b'*40),'idle')
        self.assertTrue(self.pool.eligible('qsv'))
        self.assertEqual(self.poll(version=0,software=pool.SOFTWARE),'upgrade')
        self.assertEqual(self.pool.public()['workers'][0]['status'],'Update required')
        self.assertFalse(self.pool.eligible('qsv'))

    def test_unreported_or_invalid_build_is_unknown(self):
        for msg in ({'software':'<bad>','revision':['bad']},{}):
            self.poll(software='0.5.8',revision='c'*40)
            self.assertEqual(self.poll(**msg),'idle')
            node=self.pool.public()['workers'][0]
            self.assertEqual((node['software'],node['revision']),('',''))
            self.assertTrue(node['online'])

    def test_storage_policy_and_idle_worker_cleanup(self):
        with self.assertRaises(ValueError):
            self.pool.configure(dict(action='cleanupPolicy',hours=-1))
        self.pool.configure(dict(action='cleanupPolicy',hours=168))
        self.assertEqual(json.loads(self.pool.path.read_text())['cleanupHours'],168)
        report=self.pool.storage.inspect()
        self.poll(storage=report)
        self.pool.configure(dict(action='clean',id=self.wid))
        reply=self.pool.poll(self.wid,dict(session=self.session,version=pool.VERSION,codecs=['qsv'],storage=report),'10.42.0.11')
        self.assertEqual(reply['hours'],168)
        self.assertTrue(reply['clean'])
        self.assertTrue(self.pool.public()['workers'][0]['cleaning'])
        self.poll(storage=report,cleaned=reply['clean'])
        self.assertFalse(self.pool.public()['workers'][0]['cleaning'])
        self.lab.remotes[self.wid]=dict(job='b'*16)
        with self.assertRaises(ValueError):
            self.pool.configure(dict(action='clean',id=self.wid))
        self.lab.preview=dict(job='c'*16)
        self.lab.active=dict(job='a'*16)
        for key in 'abcd':
            d=w.JOBS/(key*16)
            d.mkdir()
            (d/('pair.webm' if key=='c' else 'result.mkv')).write_bytes(b'abc')
        data=self.pool.configure(dict(action='clean'))['pool']['storage']
        self.assertEqual(data['last']['removed'],3)
        self.assertEqual(data['working'],9)
        self.assertEqual(data['count'],0)

    def test_matching_and_expiry(self):
        m=dict(path='film.mkv')
        p=dict(encoder='qsv')
        self.assertEqual(self.lab.slot(m,p),self.wid)
        self.assertIsNone(self.lab.slot(m,p,preview=True))
        self.assertIsNone(self.lab.slot(dict(root='/other',path='film.mkv'),p))
        self.assertIsNone(self.lab.slot(m,dict(encoder='nvenc')))
        self.assertEqual(self.lab.slot(m,dict(encoder='x265')),'')
        self.pool.configure(dict(action='local',enabled=False))
        self.assertEqual(self.lab.slot(m,dict(encoder='x265')),self.wid)
        self.pool.configure(dict(action='enable',enabled=False,id=self.wid))
        self.assertIsNone(self.lab.slot(m,p))
        self.pool.configure(dict(action='enable',enabled=True,id=self.wid))
        self.pool.live[self.wid]['seen']-=46
        self.assertIsNone(self.lab.slot(m,p))

    def test_heartbeat_status_and_assignment_timeout(self):
        def status():
            return self.pool.public()['workers'][0]
        self.assertEqual(status()['status'],'Ready')
        self.pool.live[self.wid]['seen']-=8
        self.assertEqual(status()['status'],'Delayed')
        self.assertGreaterEqual(status()['lastSeenSeconds'],8)
        self.assertFalse(self.pool.eligible('qsv'))
        self.pool.live[self.wid]['seen']-=8
        self.pool.check_connections()
        self.pool.check_connections()
        self.assertEqual(status()['status'],'Offline')
        self.assertEqual(sum('offline' in e['message'] for e in self.lab.events.rows),1)
        self.session='2'*32
        self.assertEqual(self.poll(),'idle')
        self.assertEqual(status()['status'],'Ready')
        self.assertEqual(self.pool.eligible('qsv'),[self.wid])

    def prepare_titles(self):
        for name in ['A.mkv','B.mkv','C.mkv']:(w.MEDIA/name).write_bytes(b'clip')
        with patch.object(w,'probe',return_value=(40,dict(width=1280,height=720,codec_name='h264'))):
            self.lab.scan()
        ids=[m['id'] for m in self.lab.items.values()]
        self.lab.settings['queue']=ids.copy()
        return ids

    def prepare_episodes(self):
        ids=self.prepare_titles()
        for i in ids:
            self.lab.items[str(i)].update(type='TV',scope='a'*20)
        return ids

    @patch('threading.Thread.start')
    def test_one_sampler_then_immediate_handoff_and_restart(self,_):
        ids=self.prepare_episodes()
        lab=self.lab
        self.assertEqual(lab.starting_nodes(),[''])
        state=lab.request(dict(action='start',rev=lab.rev))
        self.assertEqual(state['samplingWait'],2)
        self.assertFalse(lab.remotes)
        lab.report('@measured 26 1104')
        lab.report('@measured 26.5 980')
        self.assertFalse(lab.remotes)
        lab.report('@plan 26.5 128')
        self.assertEqual(lab.active['id'],ids[0])
        other=lab.remotes[self.wid]
        self.assertEqual(other['id'],ids[1])
        self.assertEqual(other['sharedRF'],26.5)
        self.assertEqual(other['profile']['rf'],26)
        self.assertEqual(lab.settings['queue'],ids[2:])
        self.assertEqual(lab.snapshot()['samplingWait'],0)
        self.assertEqual(w.Lab().series_tuning,lab.series_tuning)

    @patch('threading.Thread.start')
    def test_different_show_is_dispatched_while_series_waits(self,_):
        ids=self.prepare_episodes()
        self.lab.items[str(ids[2])]['scope']='b'*20
        self.assertEqual(self.lab.starting_nodes(),['',self.wid])
        state=self.lab.request(dict(action='start',rev=self.lab.rev))
        self.assertEqual(state['settings']['queue'],[ids[1]])
        self.assertEqual(state['others'][0]['id'],ids[2])
        self.assertEqual(state['samplingWait'],1)
        self.lab.report('@plan 25 128',self.lab.remotes[self.wid])
        self.assertEqual(self.lab.snapshot()['samplingWait'],1)
        self.assertFalse(self.lab.active.get('sharedRF'))

    @patch('threading.Thread.start')
    def test_sampler_release_and_scheduling_guards(self,_):
        ids=self.prepare_episodes()
        lab=self.lab
        lab.destination['mode']='replace'
        lab.request(dict(action='start',rev=lab.rev,confirmReplacement=True))
        owner=lab.active
        owner['cancelled']=True
        lab.report('@plan 24 128')
        self.assertFalse(lab.series_tuning)
        lab.active=None
        lab.fill()
        self.assertEqual(lab.active['id'],ids[1])
        self.assertFalse(lab.remotes)
        lab.active['paused']=True
        lab.report('@plan 25 128')
        self.assertFalse(lab.remotes)
        lab.active['paused']=False
        lab.confirmed_replacements.clear()
        lab.fill()
        self.assertFalse(lab.remotes)
        lab.confirmed_replacements.add(ids[2])
        lab.fill()
        self.assertEqual(lab.remotes[self.wid]['sharedRF'],25)

    @patch('threading.Thread.start')
    def test_late_worker_waits_for_valid_plan(self,_):
        self.prepare_episodes()
        self.pool.live[self.wid]['seen']-=20
        self.lab.request(dict(action='start',rev=self.lab.rev))
        self.poll()
        self.assertFalse(self.lab.remotes)
        for value in ['nan','80','23.25']:
            with self.assertRaises(ValueError):self.lab.report('@plan '+value+' 128')
        self.assertFalse(self.lab.series_tuning)
        self.lab.report('@plan 24 128')
        self.assertEqual(self.lab.remotes[self.wid]['sharedRF'],24)
        with self.assertRaises(ValueError):self.lab.report('@plan 25 128')
        self.assertEqual(len(self.lab.series_tuning),1)

    def test_series_identity_and_fixed_quality(self):
        ids=self.prepare_episodes()
        m=self.lab.items[str(ids[0])]
        p=self.lab.settings['profiles'][0]
        key=tuning.series_key(m,p,True)
        self.assertIsNone(tuning.series_key(dict(m,type='Movie'),p,True))
        self.assertNotEqual(key,tuning.series_key(dict(m,hdr=True),p,True))
        for change in [dict(name='Other'),dict(encoder='qsv'),dict(audioMode='copy'),
                       dict(height=480),dict(min=500),dict(rf=27)]:
            self.assertNotEqual(key,tuning.series_key(m,dict(p,**change),True))
        self.lab.settings['tune']=False
        self.assertEqual(self.lab.starting_nodes(),['',self.wid])
        self.lab.settings['tune']=True
        self.lab.settings['ranges'][str(ids[1])]=dict(min=700,max=1100)
        self.assertEqual(self.lab.starting_nodes(),['',self.wid])

    def test_corrections_are_bounded_and_ignore_old_parallel_results(self):
        job=dict(job='first',tuningVersion='first',rf=26,highTier=False,audioBudget=128,
                 rounds=[],profile=self.lab.settings['profiles'][0])
        entry=tuning.calibration(job)
        self.assertIsNone(tuning.refine(entry,job,1265))
        self.assertEqual(tuning.refine(entry,job,2500),28.5)
        self.assertIsNone(tuning.refine(entry,dict(job,job='late'),500))
        self.assertEqual(entry['rf'],28.5)
        job.update(job='next',tuningVersion=entry['version'])
        self.assertLess(tuning.refine(entry,job,500),28.5)
        job.update(job='qsv',tuningVersion='qsv',highTier=True,audioBudget=320,
                   profile=dict(job['profile'],encoder='qsv'))
        entry=tuning.calibration(job)
        self.assertIsNone(tuning.refine(entry,job,1400))
        self.assertEqual(tuning.refine(entry,job,1800)%1,0)

    def test_start_count_respects_queue_order_modes_and_codecs(self):
        ids=self.prepare_titles()
        c=self.lab.settings
        self.assertEqual(self.lab.snapshot()['starting'],['',self.wid])
        self.pool.live[self.wid]['seen']-=8
        self.assertEqual(self.lab.snapshot()['starting'],[''])
        self.poll()
        self.assertEqual(self.lab.snapshot()['starting'],['',self.wid])
        c['auto']=False
        self.assertEqual(self.lab.starting_nodes(),[''])
        c['auto']=True
        c['choices'][str(ids[0])]=0
        c['profiles'][0]['encoder']='qsv'
        self.assertEqual(self.lab.starting_nodes(),[self.wid,''])
        self.pool.configure(dict(action='enable',enabled=False,id=self.wid))
        self.assertEqual(self.lab.starting_nodes(),[])
        self.pool.configure(dict(action='enable',enabled=True,id=self.wid))
        self.lab.items[str(ids[0])]['root']='/unshared'
        self.assertEqual(self.lab.starting_nodes(),[])

    @patch('threading.Thread.start')
    def test_append_confirmed_fills_idle_slot_and_limits_approval(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        lab.settings['queue']=ids[:1]
        lab.destination['mode']='replace'
        lab.request(dict(action='start',rev=lab.rev,confirmReplacement=True))
        request=dict(action='appendConfirmed',rev=lab.rev,ids=ids[1:])
        for change in [{},dict(confirmReplacement=True,ids=ids[:1]),
                       dict(confirmReplacement=True,rev='stale')]:
            with self.assertRaises(ValueError):
                lab.request({**request,**change})
        self.assertFalse(lab.confirmed_replacements)
        self.assertEqual(lab.settings['queue'],[])
        lab.request(dict(request,confirmReplacement=True))
        self.assertEqual([a['id'] for a in lab.jobs()],ids[:2])
        self.assertEqual(lab.confirmed_replacements,set(ids[2:]))
        lab.request(dict(action='save',rev=lab.rev,settings=dict(lab.settings,queue=[])))
        self.assertFalse(lab.confirmed_replacements)

    @patch('threading.Thread.start')
    def test_clear_queue_preserves_active_encodes(self,_):
        ids=self.prepare_titles()
        self.lab.destination['mode']='replace'
        previous=self.lab.rev
        state=self.lab.request(dict(action='start',rev=previous,confirmReplacement=True))
        self.assertEqual(self.lab.confirmed_replacements,set(ids[2:]))
        with self.assertRaisesRegex(ValueError,'queue changed'):
            self.lab.request(dict(action='clearQueue',rev=previous))
        self.assertEqual(self.lab.settings['queue'],ids[2:])
        cleared=self.lab.request(dict(action='clearQueue',rev=state['rev']))
        self.assertEqual(cleared['settings']['queue'],[])
        self.assertFalse(self.lab.confirmed_replacements)
        self.assertTrue(cleared['running'])
        self.assertEqual([a['id'] for a in self.lab.jobs()],ids[:2])
        self.assertEqual(json.loads(w.STATE.read_text())['settings']['queue'],[])

    @patch('threading.Thread.start')
    def test_late_worker_joins_once(self,_):
        ids=self.prepare_titles()
        self.pool.live[self.wid]['seen']-=18
        self.assertEqual(self.lab.snapshot()['starting'],[''])
        self.lab.request(dict(action='start',rev=self.lab.rev))
        self.assertEqual(self.lab.settings['queue'],ids[1:])
        self.session='2'*32
        self.poll()
        self.poll()
        self.assertEqual([a['id'] for a in self.lab.jobs()],ids[:2])
        self.assertEqual(self.lab.settings['queue'],ids[2:])
        self.assertEqual(self.lab.remotes[self.wid]['id'],ids[1])

    @patch('threading.Thread.start')
    def test_late_worker_respects_holds_and_confirmations(self,_):
        ids=self.prepare_titles()
        def reconnect():
            self.pool.live[self.wid]['seen']-=20
            self.poll()
            self.assertFalse(self.lab.remotes)
            self.assertEqual(self.lab.settings['queue'],ids[1:])
        self.pool.live[self.wid]['seen']-=18
        self.lab.request(dict(action='start',rev=self.lab.rev))
        self.lab.running=False
        reconnect()
        self.lab.running=True
        self.lab.settings['auto']=False
        reconnect()
        self.lab.settings['auto']=True
        self.lab.active['paused']=True
        reconnect()
        self.lab.active['paused']=False
        self.lab.destination['mode']='replace'
        reconnect()

    def test_distinct_assignments_and_crash_recovery(self):
        for name in ['A.mkv','B.mkv','C.mkv']:(w.MEDIA/name).write_bytes(b'clip')
        with patch.object(w,'probe',return_value=(40,dict(width=1280,height=720,codec_name='h264'))),patch('threading.Thread.start'):
            self.lab.scan()
            c=self.lab.settings
            ids=[m['id'] for m in self.lab.items.values()]
            c['queue']=ids.copy()
            c['profiles'][0]['encoder']='qsv'
            c['choices'][str(ids[1])]=0
            state=self.lab.request(dict(action='start',rev=self.lab.rev))
            self.assertEqual(state['active']['id'],ids[0])
            self.assertEqual(state['others'][0]['id'],ids[1])
            self.assertEqual(c['queue'],ids[2:])
            self.assertNotEqual(state['active']['job'],state['others'][0]['job'])
            self.assertIsNone(self.lab.slot(self.lab.items[str(ids[1])],c['profiles'][0]))
            with self.assertRaises(ValueError):
                self.pool.configure(dict(action='remove',id=self.wid))
            with self.assertRaises(ValueError):
                self.lab.request(dict(action='save',rev=self.lab.rev,settings=dict(c,queue=ids[1:])))
            recovered=w.Lab()
            self.assertEqual(recovered.settings['queue'],ids)
            self.assertEqual(len(recovered.history),2)
            self.assertFalse(recovered.jobs())

    def expire_remote(self):
        lab=self.lab
        a=lab.remotes[self.wid]
        m=lab.items[str(a['id'])]
        self.pool.live[self.wid]['seen']-=60
        with patch.object(pool,'STALE',-1),patch.object(w,'inhibit',return_value=None):
            lab.encode(w.safe_dir(a['job']),m,1,0,True,a)
        self.assertEqual(lab.history[0]['status'],'Interrupted')
        self.assertFalse((w.safe_dir(a['job'])/'result.mkv').exists())
        self.assertNotIn(self.wid,self.pool.tickets)
        return a

    @patch('threading.Thread.start')
    def test_disconnect_requeues_only_approved_file_and_continues(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        lab.destination['mode']='replace'
        lab.request(dict(action='start',rev=lab.rev,confirmReplacement=True))
        lab.confirmed_replacements.clear()  # remaining title lacks consent
        a=self.expire_remote()
        self.assertTrue(lab.running)
        self.assertEqual(lab.settings['queue'],ids[1:])
        self.assertEqual(lab.confirmed_replacements,{ids[1]})
        self.assertEqual(self.poll(job=a['job'],exit=0),'stop')
        with self.assertRaises(ValueError):
            self.pool.upload(self.wid,a['job'],self.session,0,b'old')
        self.poll()
        self.assertNotIn(self.wid,lab.remotes)
        lab.active=None  # healthy coordinator is free now
        lab.fill()
        self.assertEqual(lab.active['id'],a['id'])
        self.assertNotEqual(lab.active['job'],a['job'])
        self.assertEqual(lab.settings['queue'],ids[2:])
        self.assertFalse(lab.confirmed_replacements)

    @patch('threading.Thread.start')
    def test_disconnect_never_restarts_a_stopped_queue(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        lab.destination['mode']='replace'
        lab.request(dict(action='start',rev=lab.rev,confirmReplacement=True))
        lab.running=False
        self.expire_remote()
        self.poll()
        self.assertFalse(lab.running)
        self.assertEqual(lab.settings['queue'],ids[1:])
        self.assertNotIn(ids[1],lab.confirmed_replacements)
        self.assertFalse(lab.remotes)

    @patch('threading.Thread.start')
    def test_disconnect_after_clear_does_not_restore_approval(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        lab.destination['mode']='replace'
        lab.request(dict(action='start',rev=lab.rev,confirmReplacement=True))
        lab.request(dict(action='clearQueue',rev=lab.rev))
        self.expire_remote()
        self.assertFalse(lab.confirmed_replacements)
        self.assertEqual(lab.settings['queue'],[ids[1]])
        self.assertFalse(lab.running)

    @patch('threading.Thread.start')
    def test_disconnect_preserves_manual_mode(self,_):
        ids=self.prepare_titles()
        self.lab.settings['auto']=False
        self.pool.config['local']=False
        self.lab.request(dict(action='start',rev=self.lab.rev))
        self.expire_remote()
        self.assertEqual(self.lab.settings['queue'],ids)
        self.assertFalse(self.lab.running)
        self.poll()
        self.assertFalse(self.lab.jobs())

    def fail_remote(self,**flags):
        lab=self.lab
        a=lab.remotes[self.wid]
        def finish(_):
            self.assertEqual(self.poll(),'encode')
            self.assertEqual(self.poll(job=a['job'],exit=1,**flags),'accepted')
        with patch.object(self.pool.changed,'wait',side_effect=finish),patch.object(w,'inhibit',return_value=None):
            lab.encode(w.safe_dir(a['job']),lab.items[str(a['id'])],1,0,True,a)
        return a['job']

    @patch('threading.Thread.start')
    def test_probe_timeout_retries_twice_then_moves_on(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        lab.destination['mode']='replace'
        self.pool.config['local']=False
        lab.request(dict(action='start',rev=lab.rev,confirmReplacement=True))
        for n in (1,2):
            old=self.fail_remote(probeTimeout=True)
            self.assertEqual(lab.history[0]['status'],'Interrupted')
            self.assertIn(f'retry {n} of 2',lab.history[0]['detail'])
            self.assertEqual(lab.remotes[self.wid]['id'],ids[0])
            self.assertNotEqual(lab.remotes[self.wid]['job'],old)
        job=self.fail_remote(probeTimeout=True)
        self.assertEqual(lab.history[0]['status'],'Failed')
        self.assertEqual(lab.remotes[self.wid]['id'],ids[1])
        self.assertEqual(lab.snapshot()['retryable'],[job])
        self.assertNotIn('failedSignature',lab.snapshot()['history'][0])
        self.assertTrue(lab.running)

    @patch('threading.Thread.start')
    def test_timeout_prefers_another_idle_worker(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        self.pool.config['local']=False
        lab.request(dict(action='start',rev=lab.rev))
        self.pool.config['local']=True
        self.fail_remote(probeTimeout=True)
        self.assertEqual(lab.active['id'],ids[0])
        self.assertEqual(lab.remotes[self.wid]['id'],ids[1])

    @patch('threading.Thread.start')
    def test_encoder_failure_keeps_running_and_retry_needs_consent(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        lab.destination['mode']='replace'
        lab.request(dict(action='start',rev=lab.rev,confirmReplacement=True))
        job=self.fail_remote()
        self.assertEqual(lab.remotes[self.wid]['id'],ids[2])
        self.assertTrue(lab.running)
        with self.assertRaisesRegex(ValueError,'Confirm'):
            lab.request(dict(action='retryFailed',rev=lab.rev,jobs=[job]))
        state=lab.request(dict(action='retryFailed',rev=lab.rev,jobs=[job],confirmReplacement=True))
        self.assertFalse(state['retryable'])
        self.assertEqual(lab.settings['queue'],[ids[1]])
        self.assertEqual(lab.confirmed_replacements,{ids[1]})
        with self.assertRaises(ValueError):
            lab.request(dict(action='retryFailed',rev=lab.rev,jobs=[job],confirmReplacement=True))

    @patch('threading.Thread.start')
    def test_storage_failure_pauses_and_resume_preserves_active_job(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        lab.destination['mode']='replace'
        lab.request(dict(action='start',rev=lab.rev,confirmReplacement=True))
        active=lab.active['job']
        job=self.fail_remote(storageFailure=True,lines=['Worker error: Worker disk full'])
        self.assertIn('Worker disk full',lab.snapshot()['queuePause'])
        self.assertFalse(lab.running)
        self.assertFalse(lab.remotes)
        lab.request(dict(action='retryFailed',rev=lab.rev,jobs=[job]))
        self.assertFalse(lab.running)
        self.assertEqual(lab.settings['queue'],[ids[2],ids[1]])
        with self.assertRaisesRegex(ValueError,'Confirm'):
            lab.request(dict(action='resumeQueue',rev=lab.rev))
        lab.request(dict(action='resumeQueue',rev=lab.rev,confirmReplacement=True))
        self.assertTrue(lab.running)
        self.assertEqual(lab.active['job'],active)
        self.assertEqual(lab.remotes[self.wid]['id'],ids[2])
        self.assertFalse(lab.queue_pause)

    @patch('threading.Thread.start')
    def test_missing_first_file_is_isolated(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        w.media_path(lab.items[str(ids[0])]).unlink()
        lab.request(dict(action='start',rev=lab.rev))
        self.assertEqual(lab.history[0]['id'],ids[0])
        self.assertEqual(lab.history[0]['status'],'Failed')
        self.assertEqual(lab.active['id'],ids[1])
        self.assertEqual(lab.remotes[self.wid]['id'],ids[2])

    @patch('threading.Thread.start')
    def test_full_output_and_missing_mount_do_not_drain_queue(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        with patch.object(w.shutil,'disk_usage',return_value=Mock(free=0)):
            with self.assertRaisesRegex(ValueError,'full'):
                lab.request(dict(action='start',rev=lab.rev))
        self.assertIn('full',lab.queue_pause)
        self.assertFalse(lab.running)
        w.MEDIA.rename(self.root/'unmounted')
        with self.assertRaises(OSError):
            lab.request(dict(action='start',rev=lab.rev))
        self.assertFalse(lab.running)
        self.assertEqual(lab.settings['queue'],ids)

    @patch('threading.Thread.start')
    def test_timeout_after_clear_does_not_restore_job(self,_):
        self.prepare_titles()
        lab=self.lab
        lab.request(dict(action='start',rev=lab.rev))
        lab.request(dict(action='clearQueue',rev=lab.rev))
        self.fail_remote(probeTimeout=True)
        self.assertFalse(lab.remotes)
        self.assertFalse(lab.settings['queue'])

    @patch('threading.Thread.start')
    def test_failure_after_publish_begins_requires_manual_review(self,_):
        ids=self.prepare_titles()
        lab=self.lab
        lab.request(dict(action='start',rev=lab.rev))
        a=lab.remotes[self.wid]
        d=w.safe_dir(a['job'])
        (d/'result.mkv').write_bytes(b'ok')
        with patch.object(w,'inhibit',return_value=None),patch.object(self.pool,'run',return_value=0), \
             patch.object(w,'probe',return_value=(40,{})),patch.object(w,'verify_video'), \
             patch.object(lab,'publish',side_effect=OSError('Archive unavailable')):
            lab.encode(d,lab.items[str(a['id'])],1,0,True,a)
        self.assertIn('Archive unavailable',lab.queue_pause)
        self.assertFalse(lab.running)
        self.assertEqual(lab.settings['queue'],ids[2:])
        self.assertFalse(lab.retryable_jobs())

    @patch('threading.Thread.start')
    def test_retry_excludes_cleared_or_changed_files(self,_):
        self.prepare_titles()
        lab=self.lab
        lab.request(dict(action='start',rev=lab.rev))
        job=self.fail_remote()
        lab.request(dict(action='clearHistory',jobs=[job],rev=lab.rev))
        self.assertFalse(lab.retryable_jobs())
        lab.request(dict(action='restoreHistory',jobs=[job],rev=lab.rev))
        self.assertIn(job,lab.retryable_jobs())
        m=lab.items[str(lab.history[0]['id'])]
        m['signature']=[*m['signature'][:-1],0]
        self.assertFalse(lab.retryable_jobs())

    def test_slow_probe_heartbeats_and_obeys_stop(self):
        client=agent.Agent.__new__(agent.Agent)
        client.poll=Mock(return_value=dict(action='continue'))
        with patch.object(agent,'wait',side_effect=[Mock(done=False),Mock(done=True)]),patch.object(w,'probe',return_value=(5,{})) as probe:
            self.assertEqual(client.probe_source('job','test'),(5,{}))
            probe.assert_called_once_with('test',timeout=90)
            self.assertEqual(client.poll.call_count,2)
        client.poll.return_value=dict(action='stop')
        with patch.object(agent,'wait',return_value=Mock(done=False)),patch.object(w,'probe'):
            self.assertIsNone(client.probe_source('job','test'))
        # Cancellation must not block waiting on a hung ffprobe thread.
        gate=threading.Event()
        def blocked(*_,**__):
            gate.wait(5)
            return (5,{})
        start=time.monotonic()
        with patch.object(agent,'wait',return_value=Mock(done=False)),patch.object(w,'probe',side_effect=blocked):
            self.assertIsNone(client.probe_source('job','test'))
        self.assertLess(time.monotonic()-start,1.0)
        gate.set()

    @patch('threading.Thread.start')
    def test_deleted_movie_folder_is_isolated_while_unmounted_root_pauses(self,_):
        folder=w.MEDIA/'Deleted Movie (2020)'
        folder.mkdir()
        movie=folder/'Deleted Movie (2020).mkv'
        movie.write_bytes(b'movie')
        with patch.object(w,'probe',return_value=(40,dict(width=1280,height=720,codec_name='h264'))):
            self.lab.scan()
        m=next(iter(self.lab.items.values()))
        w.shutil.rmtree(folder)
        with self.assertRaises(w.FileIssue):
            w.check_queued_source(m)

    @patch('threading.Thread.start')
    def test_consecutive_remote_failures_pause_queue(self,_):
        for name in ['D.mkv','E.mkv']:
            (w.MEDIA/name).write_bytes(b'clip')
        ids=self.prepare_titles()
        lab=self.lab
        self.pool.config['local']=False
        lab.request(dict(action='start',rev=lab.rev))
        self.fail_remote()
        self.assertTrue(lab.running)
        self.fail_remote()
        self.assertTrue(lab.running)
        self.fail_remote()
        self.assertFalse(lab.running)
        self.assertIn('3 different files in a row',lab.queue_pause)

    def test_transport_loss_and_encoder_failure_have_distinct_outcomes(self):
        for lost in (True,False):
            a=dict(job='a'*16,worker=self.wid,profile=dict(encoder='x265'),cancelled=False,paused=False)
            src=w.MEDIA/'source.mkv'
            src.write_bytes(b'abc')
            tmp=self.root/str(lost)
            def finish(_):
                self.assertEqual(self.poll(),'encode')
                self.assertEqual(self.poll(job=a['job'],exit=1,disconnected=lost),'accepted')
            with patch.object(self.pool.changed,'wait',side_effect=finish):
                if lost:
                    with self.assertRaisesRegex(ValueError,'disconnected'):
                        self.pool.run(a,src,tmp,{},lambda l:None)
                else:
                    self.assertEqual(self.pool.run(a,src,tmp,{},lambda l:None),1)
            self.assertEqual(bool(a.get('lost')),lost)

    def test_sleep_lock_released_on_job_exception(self):
        path=w.LAB/'inhibit.sock'
        with agent.socket.socket(agent.socket.AF_UNIX,agent.socket.SOCK_STREAM) as listener:
            listener.bind(str(path))
            listener.listen()
            listener.settimeout(3)
            released=threading.Event()
            def respond():
                conn,_=listener.accept()
                with conn:
                    conn.sendall(b'1')
                    if not conn.recv(1):released.set()
            t=threading.Thread(target=respond,daemon=True)
            t.start()
            with self.assertRaisesRegex(ValueError,'test'):
                with agent.sleep_guard():
                    self.assertFalse(released.is_set())
                    raise ValueError('test')
            self.assertTrue(released.wait(timeout=2))
            t.join(timeout=2)

    def test_waiting_worker_wakes_on_ticket_without_losing_heartbeat(self):
        waiting=threading.Event()
        original=self.pool.changed.wait_for
        def wait(predicate,timeout):
            waiting.set()
            return original(predicate,timeout)
        responses=[]
        msg=dict(waitForJob=True,session=self.session,version=pool.VERSION,codecs=['x265'],
                 studio=True,healthModes=True)
        with patch.object(self.pool.changed,'wait_for',side_effect=wait):
            poll=threading.Thread(target=lambda:responses.append(self.pool.poll(self.wid,msg,'local')),daemon=True)
            poll.start()
            self.assertTrue(waiting.wait(1))
            src=w.MEDIA/'source.mkv'
            src.write_bytes(b'abc')
            a=dict(job='a'*16,worker=self.wid,profile=dict(encoder='x265'),cancelled=False,paused=False)
            spec=dict(task='health',depth='metadata')
            task=threading.Thread(target=self.pool.run,args=(a,src,self.root/'out',spec,lambda l:None),daemon=True)
            task.start()
            poll.join(1)
            self.assertFalse(poll.is_alive())
            self.assertEqual(responses[0]['action'],'encode')
            self.assertEqual(self.poll(job=a['job'],exit=1),'accepted')
            task.join(1)
            self.assertFalse(task.is_alive())
        with patch.object(self.pool.changed,'wait_for',return_value=False):
            self.assertTrue(self.pool.poll(self.wid,msg,'local')['waited'])
        self.assertFalse(self.pool.poll(self.wid,dict(msg,waitForJob=False),'local')['waited'])

    def test_fenced_transfer_and_late_results(self):
        job='a'*16
        a=dict(job=job,worker=self.wid,profile=dict(encoder='qsv'),cancelled=False,paused=False)
        self.lab.remotes[self.wid]=a
        src=w.MEDIA/'source.mkv'
        src.write_bytes(b'abc')
        tmp=self.root/'result'
        finished=[]
        thread=threading.Thread(target=lambda:finished.append(self.pool.run(a,src,tmp,{},lambda l:None)),daemon=True)
        thread.start()
        for _ in range(100):
            if self.pool.tickets:break
            time.sleep(.01)
        self.assertEqual(self.poll(),'encode')
        self.assertEqual(self.poll(),'idle')
        self.assertEqual(self.poll(job='b'*16),'stop')
        a['paused']=True
        self.assertEqual(self.poll(job=job),'pause')
        a['paused']=False
        for attempt,session,off in [('b'*16,self.session,0),(job,'2'*32,0),(job,self.session,5)]:
            with self.assertRaises(ValueError):self.pool.upload(self.wid,attempt,session,off,b'xyz')
        self.pool.upload(self.wid,job,self.session,0,b'xyz')
        with self.assertRaises(ValueError):
            self.poll(job=job,exit=0,bytes=3,digest='wrong')
        self.assertEqual(self.poll(job=job,exit=0,bytes=3,digest=hashlib.sha256(b'xyz').hexdigest()),'accepted')
        thread.join(2)
        self.assertEqual(finished,[0])
        self.assertEqual(tmp.read_bytes(),b'xyz')
        with self.assertRaises(ValueError):self.pool.upload(self.wid,job,self.session,3,b'x')


class ResourceTests(unittest.TestCase):
    def test_guest_usage_excludes_file_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'jt-cpu').write_text('usage_usec 2000000')
            (root/'jt-memory').write_text('MemTotal: 2048 kB\nMemAvailable: 2000 kB')
            (root/'jt-stat').write_text('file 524288')
            (root/'jt-usage').write_text('1048576')
            with patch.object(resources,'GUEST',root/'jt-cpu'),patch.object(resources,'capacity',return_value=4):
                _,busy,ram,cores,scope=resources.sample()
            self.assertEqual((busy,ram,cores,scope),(.5,.25,4,'Guest'))

    def test_cpu_delta_and_quota(self):
        with patch.object(resources,'previous',None), patch.object(resources,'usage',None),patch.object(resources,'sample',side_effect=[(1,1,.25,4,'Guest'),(3,2,.2,4,'Guest')]):
            self.assertIsNone(resources.metrics()['cpu'])
            self.assertEqual(resources.metrics()['cpu'],50)
        with tempfile.TemporaryDirectory() as tmp,patch.object(resources,'CG',Path(tmp)),patch('os.sched_getaffinity',return_value={2,4,6,8}):
            self.assertEqual(resources.capacity(),4)
            (Path(tmp)/'cpu.max').write_text('200000 100000')
            self.assertEqual(resources.capacity(),2)
            with patch.dict(os.environ,JT_CONTAINER='1'):
                self.assertIn('log-level=error:pools=2',encoders.video('x265','',26)[1])

    def test_resources_handles_malformed_lines_and_missing_stat_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'meminfo'
            p.write_text('\nMemTotal: 4096 kB\nBadLine nonint\nMemAvailable: 2048 kB\n')
            self.assertEqual(resources.counters(p),{'MemTotal:':4096,'MemAvailable:':2048})
        with patch.object(resources,'sample',side_effect=OSError('cgroup missing')):
            m=resources.metrics()
            self.assertIsNone(m['ram'])
