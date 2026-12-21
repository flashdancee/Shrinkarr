"""Run on stdin in the built container so we test the shipped scorer and code."""
from pathlib import Path
import subprocess
import tempfile

import studio

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    source = work / 'source.mkv'
    sample = work / 'sample.mkv'
    ffmpeg = ['ffmpeg', '-nostdin', '-v', 'error']
    subprocess.run(ffmpeg + ['-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=12:d=6',
                              '-c:v', 'ffv1', source], check=True)
    subprocess.run(ffmpeg + ['-i', source, '-c:v', 'libx264', '-crf', '25', sample], check=True)
    scores = studio.score(source, sample, 0, work, dict(width=320, height=180))
    assert len(scores) == 6 and all(0 < score <= 100 for score in scores), scores
    print('Quality Lab scores', scores)

    # Verify the shipped full encode path retains accessibility metadata.
    import encoders
    import json
    import worker
    tagged = work / 'tagged.mkv'
    subprocess.run(ffmpeg + ['-i', source, '-f', 'lavfi', '-i', 'sine=duration=6:sample_rate=48000',
        '-c:v', 'copy', '-c:a', 'eac3', '-ac', '6', '-b:a', '448k',
        '-disposition:a:0', 'default+visual_impaired', '-metadata:s:a:0', 'language=eng',
        '-metadata:s:a:0', 'title=Descriptive', tagged], check=True)
    assert worker.probe(tagged)[1]['audioStatus'] == 'only'
    for codec, options in [('eac3', ['copy']), ('aac', ['aac', '-ac:a:0', '2', '-b:a:0', '128k'])]:
        output = work / (codec + '.mkv')
        assert encoders.encode('x264', '', str(tagged), str(output), '24', '0', 'full', '0',
                               '6', '720', '-map', '0:a:0', '-c:a:0', *options) == 0
        track = json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','a',
            '-show_streams','-of','json',output]))['streams'][0]
        assert track['codec_name'] == codec and track['disposition']['visual_impaired']
        assert track['tags']['language'] == 'eng' and track['tags']['title'] == 'Descriptive'
        assert worker.probe(output)[1]['audioStatus'] == 'only'
    print('Descriptive track metadata survived copy and AAC conversion')
