"""Disk-backed recorder sessions. Only generated IDs are filesystem keys."""
import fcntl
import os
import re
import shutil
import stat
import subprocess
import tempfile
import uuid
from datetime import datetime
from contextlib import contextmanager
from pathlib import Path

ROOT = Path.home() / 'Documents' / 'Irena'
ID = r'Irena-\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}-[0-9a-f]{8}'
BLOCK = 256 * 1024


class Problem(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def directories():
    drafts = ROOT / '.drafts'
    for directory in (ROOT, drafts):
        if directory.is_symlink():
            raise Problem(403, 'Unsafe storage directory')
        if not directory.exists():
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            sync_dir(directory.parent)
    return drafts


def create():
    drafts = directories()
    rid = datetime.now().strftime('Irena-%Y-%m-%d_%H-%M-%S-') + uuid.uuid4().hex[:8]
    (drafts / rid).mkdir(mode=0o700)
    sync_dir(drafts)
    return rid


def mp3(rid):
    if not re.fullmatch(ID, rid):
        raise Problem(404, 'Unknown recording')
    return ROOT / (rid + '.mp3')


def regular(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode):
        raise Problem(403, 'Unsafe storage entry')
    return True


def pending():
    drafts = directories()
    ids = {p.name for p in drafts.iterdir() if re.fullmatch(ID, p.name)
           and not p.is_symlink() and p.is_dir() and regular(p / '0')}
    ids.update(p.stem for p in ROOT.glob('*.mp3') if re.fullmatch(ID, p.stem)
               and not p.is_symlink() and p.is_file())
    return [{'id': rid, 'name': mp3(rid).name} for rid in sorted(ids)
            if not regular(mp3(rid).with_suffix('.txt'))]


@contextmanager
def session(rid):
    audio = mp3(rid)
    draft = directories() / rid
    try:
        fd = os.open(draft, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        if regular(audio):
            yield None, audio
            return
        raise Problem(404, 'Unknown recording') from None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield draft, audio
    finally:
        os.close(fd)


def copy_body(reader, output, length):
    while length:
        data = reader.read(min(BLOCK, length))
        if not data:
            raise Problem(400, 'Incomplete upload')
        output.write(data)
        length -= len(data)


def publish(tmp, dest):
    tmp.flush()
    os.fsync(tmp.fileno())
    os.replace(tmp.name, dest)
    sync_dir(dest.parent)


@contextmanager
def temporary(directory):
    with tempfile.NamedTemporaryFile(dir=directory, prefix='.partial-', delete=False) as f:
        try:
            yield f
        finally:
            Path(f.name).unlink(missing_ok=True)


def chunk(rid, seq, reader, length):
    with session(rid) as (draft, audio):
        if regular(audio):
            raise Problem(409, 'Already finished')
        path = draft / str(seq)
        if seq and not regular(draft / str(seq - 1)):
            raise Problem(409, 'Missing previous chunk')
        with temporary(draft) as tmp:
            copy_body(reader, tmp, length)
            if regular(path):
                tmp.seek(0)
                with path.open('rb') as old:
                    while True:
                        block = tmp.read(BLOCK)
                        if block != old.read(BLOCK):
                            raise Problem(409, 'Conflicting chunk')
                        if not block:
                            break
                sync_dir(draft)
            else:
                publish(tmp, path)


def finish(rid, ffmpeg):
    with session(rid) as (draft, audio):
        if not regular(audio):
            if not regular(draft / '0'):
                raise Problem(409, 'No chunks yet')
            if not ffmpeg:
                raise Problem(503, 'Install ffmpeg to finish this recording')
            with temporary(draft) as out:
                cmd = [ffmpeg, '-v', 'error', '-nostdin', '-xerror', '-y',
                       '-protocol_whitelist', 'pipe', '-f', 'matroska', '-i', 'pipe:0',
                       '-map', '0:a:0', '-c:a', 'libmp3lame', '-f', 'mp3', out.name]
                with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
                    try:
                        seq = 0
                        while regular(draft / str(seq)):
                            with (draft / str(seq)).open('rb') as part:
                                shutil.copyfileobj(part, proc.stdin, BLOCK)
                            seq += 1
                    except BrokenPipeError:
                        pass
                    finally:
                        try:
                            proc.stdin.close()
                        except BrokenPipeError:
                            pass
                    if proc.wait() or not os.fstat(out.fileno()).st_size:
                        raise Problem(422, 'Could not convert WebM/Opus recording')
                publish(out, audio)
        # The published MP3 is the commit marker. Retry cleanup after a crash.
        sync_dir(ROOT)
        if draft and draft.exists():
            shutil.rmtree(draft)
            sync_dir(draft.parent)
        return audio.name
