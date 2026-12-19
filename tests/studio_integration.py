"""Exercise both nodes using disposable media, state and worker credentials."""
from contextlib import ExitStack
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, build_opener, HTTPCookieProcessor

ROOT=Path(__file__).resolve().parents[1]


def fixtures(media):
    media.mkdir(exist_ok=True)
    for i,title in enumerate(('Motion study 1080p','Silent sequence','Colour test S01E01')):
        args=['ffmpeg','-v','error','-nostdin','-f','lavfi','-i',
              ('testsrc2' if i!=1 else 'smptebars')+f'=size={"1920x1080" if not i else "640x360"}:rate=24']
        if i!=1:args+=['-f','lavfi','-i','sine=frequency=440','-c:a','aac']
        subprocess.run(args+['-t','12','-c:v','libx264','-preset','ultrafast','-crf','16',str(media/(title+'.mkv'))],check=True)


def run():
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        lab=Path(tmp)
        media=lab/'test-media'
        fixtures(media)

        def launch(directory,args,**extra):
            for p in [*ROOT.glob('*.py'),ROOT/'engine.sh',ROOT/'LICENSE']:
                shutil.copy2(p,directory)
            env=dict(os.environ,JT_MEDIA_ROOT=str(media),JT_CONTAINER='0',**extra)
            proc=stack.enter_context(subprocess.Popen(['python3','-u',*args],cwd=directory,env=env,
                                                        stdout=subprocess.PIPE,text=True))
            stack.callback(proc.terminate)
            return proc

        shutil.copytree(ROOT/'live',lab/'live')
        shutil.copytree(ROOT/'web/assets',lab/'web/assets')
        server=launch(lab,['server.py','--port','0'])
        base='http://127.0.0.1:'+server.stdout.readline().split(',')[0].split()[-1]
        browser=build_opener(HTTPCookieProcessor())

        def api(action='',endpoint='studio',**body):
            request=Request(base+'/api/'+endpoint)
            if action:
                request.add_header('Origin',base)
                request.add_header('Content-Type','application/json')
                request.data=json.dumps(dict(action=action,**body)).encode()
            with browser.open(request,timeout=15) as r:
                return r.read() if endpoint=='review' else json.load(r)

        api('setup','session',code=(lab/'.lab/setup-code').read_text(),newPassword='temporary test password')
        directory=lab/'worker'
        directory.mkdir()
        token=directory/'token'
        token.write_text(api('add','workers',name='Test worker')['token'])
        launch(directory,['agent.py'],JT_COORDINATOR=base,JT_TOKEN_FILE=str(token))
        for _ in range(100):
            state=api(endpoint='state')
            if state['pool']['workers'][0]['online']:break
            time.sleep(.2)
        assert state['pool']['workers'][0]['online']
        config=api('config')['config']
        assert not config['enabled']
        config.update(folder=str(media),age=0,bitrate=0,savings=0)
        assert api('dry',config=config)['count']==1
        assert not api(endpoint='state')['settings']['queue']
        assert not api('analytics')['tracked']
        api('check')
        for _ in range(100):
            health=api('health')
            if not health['running']:break
            time.sleep(.25)
        assert health['checked']==3 and health['issues']==1
        row=health['rows'][0]
        assert row['windows'][0]['kind']=='no audio'
        assert len(api('view','review',health=row['id'],index=0))>500
        assert api('check')['remaining']==0
        item=next(m for m in state['items'].values() if m['type']=='TV')
        assert api('quality')['vmaf']
        api('compare',id=item['id'],profiles=[0,3],at=1)
        for _ in range(240):
            result=api('quality')
            if not result['running']:break
            time.sleep(.5)
        assert len(result['clips'])==3 and not result['error']
        scores=result['runs'][0]['results']
        assert len({r['worker'] for r in scores})==2
        assert all(len(r['timeline'])==6 and r['score']>0 for r in scores)
        for key in result['clips']:
            assert browser.open(base+'/comparison/'+key).read(4)==bytes.fromhex('1a45dfa3')
        if len(sys.argv)>1:subprocess.run(['node',sys.argv[1],base],check=True)
        assert not api('discard')['clips']
        assert not list((lab/'.lab/comparisons').iterdir())
        assert not list((lab/'output').iterdir())
        assert not api(endpoint='state')['settings']['queue']
        hour=datetime.now().hour
        config.update(begin=hour,end=(hour+1)%24,scan=True,enabled=True,enqueue=True)
        api('save',config=config)
        for _ in range(40):
            state=api(endpoint='state')
            if state['settings']['queue']:break
            time.sleep(.25)
        assert len(state['settings']['queue'])==1 and not state['active']
        config.update(enabled=False)
        api('save',config=config)
        print('Verified distributed playback checks, dual VMAF scores, clips, cleanup and scheduled queueing.')


if __name__=='__main__':run()
