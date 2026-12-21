"""Run the optional browser test on a private synthetic library under .lab/."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class MockJellyfin(BaseHTTPRequestHandler):
    def do_GET(self):
        if 'Token="example-only"' not in self.headers.get('Authorization','') or 'example-only' in self.path:
            return self.send_error(401)
        if self.path.startswith('/Items?'):
            content=json.dumps({'Items':[dict(Name='Test',Type='Series',Id='a'*32,ImageTags={'Thumb':'1'})]}).encode()
        elif self.path.startswith('/Items/'+'a'*32+'/Images/Thumb?'):
            content=picture
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Length',str(len(content)))
        self.end_headers()
        self.wfile.write(content)


root=Path(__file__).resolve().parents[1]
work=root/'.lab'
work.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=work) as tmp:
    lab=Path(tmp)
    for file in ('LICENSE','studio.py','health.py','dashboard_auth.py','replacements.py','playback.py','tuning.py','scratch.py','resources.py','pool.py','app_events.py','delivery.py','server.py','encoders.py','artwork.py','worker.py','engine.sh','run.sh'):
        shutil.copy2(root/file,lab/file)
    shutil.copytree(root/'live',lab/'live')
    (lab/'web/assets').mkdir(parents=True)
    for file in ('mark.svg','shrinkarr.svg','tmdb.svg','favicon.svg','AdwaitaSans-Regular.ttf'):
        shutil.copy2(root/'web/assets'/file,lab/'web/assets'/file)
    (lab/'test-media').mkdir()
    (lab/'test-media/Test/Season 1').mkdir(parents=True)
    clip=lab/'test-media/Test/Season 1/Test S01E01.mkv'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','testsrc2=size=960x540:rate=24',
                    '-f','lavfi','-i','sine=sample_rate=48000','-t','14','-c:v','libx264',
                    '-preset','ultrafast','-c:a','aac','-b:a','256k',clip],check=True)
    original=clip.read_bytes()
    (lab/'output/Alternate').mkdir(parents=True)
    (lab/'archive/Originals').mkdir(parents=True)
    with subprocess.Popen([lab/'run.sh','--port','18765'],cwd=lab,env=dict(os.environ,JT_MACHINE_NAME='QSV & friends',JT_MEDIA_ROOT=str(lab/'test-media'))) as server:
        try:
            from urllib.request import urlopen
            for _ in range(120):
                try:
                    with urlopen('http://127.0.0.1:18765/',timeout=1): break
                except OSError:
                    time.sleep(0.2)
            if server.poll() is not None:
                raise RuntimeError('Isolated test server did not start')
            orphan=lab/'.lab/jobs'/('d'*16)
            orphan.mkdir()
            (orphan/'result.mkv').write_bytes(b'x'*4096)
            (orphan/'job.log').write_bytes(b'keep me')
            picture=subprocess.check_output(['ffmpeg','-v','error','-f','lavfi','-i','color=blue:size=320x180',
                 '-frames:v','1','-c:v','libwebp','-f','image2pipe','pipe:1'])
            with ThreadingHTTPServer(('127.0.0.1',0),MockJellyfin) as mock:
                threading.Thread(target=mock.serve_forever,daemon=True).start()
                try:
                    subprocess.run(['node',root/'tests/live.cjs'],cwd=root,check=True,
                        env=dict(os.environ,SETUP_FILE=str(lab/'.lab/setup-code'),ART_TEST_URL='http://127.0.0.1:'+str(mock.server_port)))
                finally:
                    mock.shutdown()
            assert not (lab/'.lab/jellyfin.json').exists()
            assert len(list((lab/'output/Alternate').glob('*.mkv')))==1
            archive=lab/'archive/Originals'/clip.relative_to(lab/'test-media')
            assert archive.read_bytes()==original
            assert 0<clip.stat().st_size<len(original)
            assert not list(lab.rglob('*.partial'))
            print('Custom output and in-place MKV verified. Archived source matches byte-for-byte.')
        finally:
            server.terminate()
