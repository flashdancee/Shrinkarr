"""Optional four-process smoke test on generated media, entirely under a temporary directory."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, build_opener, HTTPCookieProcessor

ROOT = Path(__file__).resolve().parents[1]


def run(disconnect=False):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        lab = Path(tmp)
        media = lab / 'test-media'
        clip = lab / 'source.mkv'
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=24',
                        '-f', 'lavfi', '-i', 'sine=sample_rate=48000', '-t', '15', '-c:v', 'libx264',
                        '-preset', 'ultrafast', '-c:a', 'aac', str(clip)], check=True)
        for series in ('First', 'Second'):
            folder = media / series / 'Season 1'
            folder.mkdir(parents=True)
            for i in range(1, 4):
                shutil.copy2(clip, folder / f'{series} S01E0{i}.mkv')

        def launch(directory, args, **options):
            for source in [*ROOT.glob('*.py'), ROOT / 'engine.sh']:
                shutil.copy2(source, directory)
            env = dict(os.environ, JT_MEDIA_ROOT=str(media), JT_CONTAINER='0', JT_MACHINE_NAME='Coordinator', **options)
            proc = stack.enter_context(subprocess.Popen(['python3', '-u', *args], cwd=directory,
                                                       env=env, stdout=subprocess.PIPE, text=True))
            stack.callback(proc.terminate)
            return proc

        server = launch(lab, ['server.py', '--port', '0'])
        address = server.stdout.readline()
        assert address.startswith('Dashboard on port '), address
        base = 'http://127.0.0.1:' + address.split(',')[0].split()[-1]

        browser=build_opener(HTTPCookieProcessor())
        def api(endpoint='state', **body):
            request = Request(base + '/api/' + endpoint)
            if body:
                request.add_header('Origin', base)
                request.add_header('Content-Type', 'application/json')
                request.data = json.dumps(body).encode()
            with browser.open(request, timeout=10) as response:
                return json.load(response)

        api('session',action='setup',code=(lab/'.lab/setup-code').read_text(),newPassword='example test passphrase')
        workers = {}
        for i in range(3):
            name = f'Worker-{i}'
            directory = lab / name
            directory.mkdir()
            token = directory / 'token'
            token.write_text(api('workers', action='add', name=name)['token'])
            workers[name] = launch(directory, ['agent.py'], JT_COORDINATOR=base, JT_TOKEN_FILE=str(token))
        for _ in range(100):
            state = api()
            if all(w['online'] for w in state['pool']['workers']):
                break
            time.sleep(.2)
        assert all(w['online'] for w in state['pool']['workers'])
        settings = state['settings']
        settings['queue'] = [m['id'] for m in sorted(state['items'].values(), key=lambda m: m['path'])]
        assert len(settings['queue']) == 6
        settings['profiles'][0].update(min=800, max=1600, rf=34)
        state = api('action', action='save', rev=state['rev'], settings=settings)
        assert len(state['starting']) == 2
        state = api('action', action='start', rev=state['rev'])
        assert state['samplingWait'] == 4
        assert len(state['others']) == 1
        if disconnect:
            # Kill only the isolated test agent, while it owns the other series.
            lost = state['others'][0]
            for _ in range(75):
                if any(j['job']==lost['job'] and j['stage'].startswith('Sampling') for j in state['others']):
                    break
                time.sleep(.1)
                state = api()
            else:
                raise AssertionError('Remote sampling did not start')
            workers[lost['machine']].terminate()
            workers[lost['machine']].wait(timeout=10)
            print('Disconnected', lost['machine'], 'during sampling', flush=True)
        for _ in range(600):
            if not state['active']:
                break
            time.sleep(.25)
            state = api()
        assert not state['active'] and not state['settings']['queue']
        history = state['history']
        if disconnect:
            interrupted = [h for h in history if h['status']=='Interrupted']
            assert len(interrupted)==1 and interrupted[0]['job']==lost['job']
            history = [h for h in history if h['status']!='Interrupted']
            retry = next(h for h in history if h['id']==lost['id'])
            assert retry['machine']!=lost['machine'] and retry['job']!=lost['job']
            print('Verified automatic reassignment to',retry['machine'])
        assert len(history) == 6
        for row in history:
            print(row['machine'], row['status'], row['rf'], len(row['rounds']), row['sharedRF'])
            assert row['status'] == 'Completed', row['detail']
        for name in ('First', 'Second'):
            rows = [row for row in history if state['items'][str(row['id'])]['title'] == name]
            assert sum(bool(row['rounds']) for row in rows) == 1
            assert sum(row['sharedRF'] is not None for row in rows) == 2
            assert len({row['rf'] for row in rows}) == 1
            assert rows[0]['rf'] != 34
        assert len(list((lab / 'output').glob('*.mkv'))) == 6
        assert not list(lab.rglob('rf-tuned.tsv'))
        print('Verified two series, two samplers and four reused settings.')


if __name__ == '__main__':
    run(disconnect='--disconnect' in sys.argv)
