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
