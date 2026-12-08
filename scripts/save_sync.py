#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Save sync with a recomp-saves server (the player's own, on the home network): the game's saves
(<user>/savedata) go up to the server after playing and come down on the other devices before the
game reads them, so a PC and a Steam Deck continue from the same save.

A Python port of the recomp-saves client and sync engine (its client/recomp_saves_client.cpp and
recomp_saves_sync.cpp), standard library only: the same bundles (a zip without compression and with
fixed times, so the same files always give the same SHA-256), the same state and backups in
<user>/save-sync/, the same rules before the game starts (plan()) and the same server calls.

Sync is on only when <user>/save_server.json exists:
    {"url": "http://192.168.1.2:42420", "token": "<from add-device>", "device": "steamdeck"}
Test runs (tools/autoplay.py's markers, MT_TIMEOUT) and RECOMP_SAVES_OFF=1 keep it off.

run.py: Session (the check before the game starts, uploads while it plays and when it ends).
The launcher: Sync (its Play page's "Save sync" section and the conflict question's two answers).
"""
import calendar
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import struct
import sys
import threading
import time
from urllib.parse import quote, urlsplit
import zlib

# The server's names for this port's saves.
GAME, SET = 'minustwo', 'saves'
# A folder with more files or bytes than this is not taken for a save: nothing in it is read, replaced or
# deleted (a wrong folder can never cost the game's files or settings).
MAX_SAVE_FILES = 2000
MAX_SAVE_BYTES = 512 << 20
BACKUPS_KEPT = 10
CONNECT_TIMEOUT, IO_TIMEOUT = 3, 30  # seconds: an absent server, a stalled transfer
QUIET = 3.0                          # a save is finished once its files have not changed for this long
RETRY_LAUNCHER, RETRY_PLAYING = 15, 60  # an unreachable server is asked again this often before / during play
BOOT_WAIT = 3.0                      # the game's start waits this long at most for the check
FINISH_WAIT = 10.0                   # and the end of a session for the last upload
# Unattended test runs (tools/autoplay.py, which uses the player's own data folder): sync stays off.
TEST_MARKERS = ('MT_AUTO_DIALOGS', 'MT_PAD_FILE', 'MT_PAD_REPLAY', 'MT_FRAME_DUMP_TRIGGER', 'MT_DUMP_DIR',
                'MT_AUDIO_DUMP', 'MT_WINDOW_BACKGROUND', 'MT_TIMEOUT')


# ---- files ----------------------------------------------------------------------------------------
def read_file(path):
    """The file's bytes, or None."""
    try:
        with open(path, 'rb') as f:
            return f.read()
    except OSError:
        return None


def write_file_atomic(path, data):
    """Written to a temporary file next to it, then renamed over it: readers see the old or the new file."""
    tmp = f'{path}.sync-tmp'
    try:
        with open(tmp, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


# ---- bundles: a zip with stored entries only -------------------------------------------------------
_LOCAL_SIG, _CENTRAL_SIG, _END_SIG = 0x04034b50, 0x02014b50, 0x06054b50
_DOS_TIME, _DOS_DATE = 0, (1 << 5) | 1  # 1980-01-01 00:00: the same bytes for the same files
_UTF8_NAMES = 0x0800


def make_bundle(files):
    """files: [(name, bytes)], names relative with '/' between folders. Sorted by name (UTF-8 bytes)."""
    zip_, central = bytearray(), bytearray()
    entries = sorted(files, key=lambda f: f[0].encode('utf-8'))
    for name, data in entries:
        raw = name.encode('utf-8')
        crc, size, offset = zlib.crc32(data) & 0xFFFFFFFF, len(data), len(zip_)
        zip_ += struct.pack('<IHHHHHIIIHH', _LOCAL_SIG, 20, _UTF8_NAMES, 0, _DOS_TIME, _DOS_DATE, crc, size, size,
                            len(raw), 0)
        zip_ += raw
        zip_ += data
        central += struct.pack('<IHHHHHHIIIHHHHHII', _CENTRAL_SIG, 20, 20, _UTF8_NAMES, 0, _DOS_TIME, _DOS_DATE,
                               crc, size, size, len(raw), 0, 0, 0, 0, 0, offset)
        central += raw
    central_at = len(zip_)
    zip_ += central
    zip_ += struct.pack('<IHHHHIIH', _END_SIG, 0, 0, len(entries), len(entries), len(central), central_at, 0)
    return bytes(zip_)


def _safe_name(raw):
    if not raw or len(raw) > 255 or any(c in raw for c in (b'\\', b':', b'\0')):
        return False
    return all(part not in (b'', b'.', b'..') for part in raw.split(b'/'))


def read_bundle(zip_):
    """([(name, bytes)], '') or (None, why): anything make_bundle would not have made, or a name that
    leaves the folder, is refused."""
    def u16(at):
        return struct.unpack_from('<H', zip_, at)[0]

    def u32(at):
        return struct.unpack_from('<I', zip_, at)[0]

    if len(zip_) < 22:
        return None, 'not a save bundle (too short)'
    end, at = -1, len(zip_) - 22
    while True:
        if u32(at) == _END_SIG:
            end = at
            break
        if at == 0 or len(zip_) - at > 22 + 65535:
            break
        at -= 1
    if end < 0:
        return None, 'not a save bundle (no zip directory)'
    count, central_size, central_at = u16(end + 10), u32(end + 12), u32(end + 16)
    if central_at + central_size > end:
        return None, 'damaged save bundle (directory out of range)'
    files, p = [], central_at
    for _ in range(count):
        if p + 46 > end or u32(p) != _CENTRAL_SIG:
            return None, 'damaged save bundle (directory entry)'
        method, crc, csize, usize = u16(p + 10), u32(p + 16), u32(p + 20), u32(p + 24)
        name_len, extra_len, comment_len, local = u16(p + 28), u16(p + 30), u16(p + 32), u32(p + 42)
        if p + 46 + name_len > end:
            return None, 'damaged save bundle (name out of range)'
        raw = bytes(zip_[p + 46:p + 46 + name_len])
        shown = raw.decode('utf-8', 'replace')
        p += 46 + name_len + extra_len + comment_len
        if method != 0 or csize != usize:
            return None, f'save bundle entry {shown} is compressed (not made by a recomp port)'
        try:
            name = raw.decode('utf-8')
        except UnicodeDecodeError:
            name = None
        if name is None or not _safe_name(raw):
            return None, f'save bundle entry has a name that is not allowed: {shown}'
        if local + 30 > len(zip_) or u32(local) != _LOCAL_SIG:
            return None, f'damaged save bundle (file header of {name})'
        data_at = local + 30 + u16(local + 26) + u16(local + 28)
        if data_at + csize > central_at:
            return None, f'damaged save bundle (data of {name} out of range)'
        data = bytes(zip_[data_at:data_at + csize])
        if zlib.crc32(data) & 0xFFFFFFFF != crc:
            return None, f'damaged save bundle ({name} fails its CRC)'
        files.append((name, data))
    return files, ''


# ---- config and state -----------------------------------------------------------------------------
def _load_json(data):
    try:
        return json.loads(data.decode('utf-8-sig'))
    except (UnicodeDecodeError, ValueError):
        return None


def _str(obj, key):
    value = obj.get(key) if isinstance(obj, dict) else None
    return value if isinstance(value, str) else ''


def _int(obj, key):
    value = obj.get(key) if isinstance(obj, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


class Config:
    def __init__(self, url='', token='', device=''):
        self.url, self.token, self.device = url, token, device


def load_config(path):
    """(Config, '') or (None, why): save_server.json."""
    data = read_file(path)
    if data is None:
        return None, 'cannot read it'
    obj = _load_json(data)
    if not isinstance(obj, dict):
        return None, 'it is not a JSON object'
    config = Config(_str(obj, 'url').rstrip('/'), _str(obj, 'token'), _str(obj, 'device'))
    if not config.url.startswith(('http://', 'https://')):
        return None, '"url" must be the server\'s address, like http://192.168.1.2:42420'
    if not config.token:
        return None, '"token" is missing (the server prints one with add-device)'
    return config, ''


class State:
    """What this device last downloaded or uploaded: revision 0 = never synced."""
    def __init__(self, rev=0, sha256=''):
        self.rev, self.sha256 = rev, sha256


def load_state(path):
    data = read_file(path)
    obj = _load_json(data) if data is not None else None
    if not isinstance(obj, dict):
        return State()
    return State(_int(obj, 'rev'), _str(obj, 'sha256'))


def save_state(path, state):
    text = '{\n "rev": %d,\n "sha256": %s\n}\n' % (state.rev, json.dumps(state.sha256, ensure_ascii=False))
    return write_file_atomic(path, text.encode('utf-8'))


# ---- times ----------------------------------------------------------------------------------------
_UTC = re.compile(r'(\d+)-(\d+)-(\d+)T(\d+):(\d+):(\d+)Z')


def utc_seconds(utc):
    """"2026-11-28T23:35:31Z" as seconds since 1970, or None."""
    match = _UTC.fullmatch(utc or '')
    if not match:
        return None
    try:
        return calendar.timegm(tuple(int(n) for n in match.groups()) + (0, 0, 0))
    except (OverflowError, ValueError):
        return None


def local_time(utc):
    """"2026-11-28T23:35:31Z" as local time, "2026-11-28 16:35"; the input unchanged if it is not that form."""
    seconds = utc_seconds(utc)
    return utc if seconds is None else time.strftime('%Y-%m-%d %H:%M', time.localtime(seconds))


def utc_now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


# ---- HTTP -----------------------------------------------------------------------------------------
class Response:
    def __init__(self, ok=False, status=0, body=b''):
        self.ok, self.status, self.body = ok, status, body  # ok False: no connection


def plain_http(url, body=b'', headers=()):
    """A GET, or a POST of `body` (application/zip) when it is not empty. Connecting gives up after 3 s, a
    stalled transfer after 30 s."""
    try:
        parts = urlsplit(url)
        connection_type = {'http': http.client.HTTPConnection, 'https': http.client.HTTPSConnection}[parts.scheme]
        connection = connection_type(parts.hostname, parts.port, timeout=CONNECT_TIMEOUT)
    except (KeyError, ValueError, TypeError):
        return Response()
    try:
        connection.connect()
        connection.sock.settimeout(IO_TIMEOUT)
        sent = {'Connection': 'close', 'User-Agent': 'recomp-saves', 'Accept-Encoding': 'identity'}
        if body:
            sent['Content-Type'] = 'application/zip'
        for header in headers:
            name, _, value = header.partition(':')
            sent[name.strip()] = value.strip()
        path = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
        connection.request('POST' if body else 'GET', path, body=body or None, headers=sent)
        response = connection.getresponse()
        return Response(True, response.status, response.read())
    except (OSError, http.client.HTTPException, ValueError):
        return Response()
    finally:
        connection.close()


# ---- the server -----------------------------------------------------------------------------------
OK, CREATED, UNCHANGED, NOT_FOUND, CONFLICT, UNAUTHORIZED, OFFLINE, ERROR = (
    'ok', 'created', 'unchanged', 'not found', 'conflict', 'unauthorized', 'offline', 'error')


class Revision:
    def __init__(self, obj=None):
        obj = obj if isinstance(obj, dict) else {}
        self.rev = _int(obj, 'rev')  # 0: none
        self.size = max(0, _int(obj, 'size'))
        self.sha256, self.device, self.uploaded = _str(obj, 'sha256'), _str(obj, 'device'), _str(obj, 'uploaded')
        self.note, self.port_version = _str(obj, 'note'), _str(obj, 'port_version')


class Server:
    def __init__(self, config, port_version='', http=plain_http):
        self.config, self.port_version, self.http = config, port_version, http

    def _set_url(self, game, set_):
        return f'{self.config.url}/v1/saves/{game}/{set_}'

    def _auth(self):
        return [f'Authorization: Bearer {self.config.token}']

    def _failure(self, response):
        """(status, why) for what a call does not handle itself."""
        if not response.ok:
            return OFFLINE, f'no connection to {self.config.url}'
        obj = _load_json(response.body)
        message = _str(obj, 'message') if isinstance(obj, dict) else ''
        if response.status == 401:
            return UNAUTHORIZED, 'the server does not know this device\'s token'
        why = f'the server answered {response.status}' + (f': {message}' if message else '')
        if not isinstance(obj, dict):
            why += f' (is {self.config.url} a recomp-saves server?)'
        return ERROR, why

    def head(self, game, set_):
        """(status, Revision, why): the set's newest revision; NOT_FOUND: nothing uploaded yet."""
        response = self.http(self._set_url(game, set_) + '?limit=1', b'', self._auth())
        if response.ok and response.status == 200:
            obj = _load_json(response.body)
            head = Revision(obj.get('head') if isinstance(obj, dict) else None)
            if head.rev > 0 and len(head.sha256) == 64:
                return OK, head, ''
            return ERROR, Revision(), 'the server\'s answer has no revision in it'
        if response.ok and response.status == 404 and _str(_load_json(response.body), 'error') == 'no_saves':
            return NOT_FOUND, Revision(), ''
        status, why = self._failure(response)
        return status, Revision(), why

    def download(self, game, set_, revision):
        """(status, bundle, why): a revision's bundle, checked against its SHA-256; NOT_FOUND: no longer kept."""
        response = self.http(f'{self._set_url(game, set_)}/{revision.rev}', b'', self._auth())
        if response.ok and response.status == 200:
            if sha256_hex(response.body) != revision.sha256:
                return ERROR, b'', f'the download of revision {revision.rev} is damaged (its SHA-256 does not match)'
            return OK, response.body, ''
        if response.ok and response.status == 404:
            return NOT_FOUND, b'', f'the server no longer keeps revision {revision.rev}'
        status, why = self._failure(response)
        return status, b'', why

    def upload(self, game, set_, bundle, base, force, note=''):
        """(status, head, why). base: the revision the local save started from (State.rev). CREATED /
        UNCHANGED: head is the server's newest revision now; CONFLICT: another device uploaded since base
        (head: its revision); force uploads anyway (the server keeps the other in its history)."""
        url = f'{self._set_url(game, set_)}?base={max(0, base)}' + ('&force=1' if force else '')
        headers = [*self._auth(), f'X-Sha256: {sha256_hex(bundle)}', f'X-Client-Time: {utc_now()}']
        if self.port_version:
            headers.append(f'X-Port-Version: {self.port_version}')
        if note:
            headers.append(f'X-Note: {quote(note, safe="-_.~")}')
        response = self.http(url, bundle, headers)
        if response.ok and response.status in (200, 201, 409):
            obj = _load_json(response.body)
            head = Revision(obj.get('head') if isinstance(obj, dict) else None)
            if response.status == 409:
                return CONFLICT, head, ''
            if head.rev > 0:
                return (CREATED if response.status == 201 else UNCHANGED), head, ''
            return ERROR, head, 'the server\'s answer has no revision in it'
        status, why = self._failure(response)
        return status, Revision(), why


# ---- what to do before the game starts ------------------------------------------------------------
IN_SYNC, UPLOAD, DOWNLOAD, NOTHING = 'in sync', 'upload', 'download', 'nothing saved'


def plan(local_sha, state, server):
    """local_sha: the local bundle's SHA-256, '' when there is no local save. server: the newest Revision,
    None if there is none."""
    if server is None or server.rev <= 0:
        return NOTHING if not local_sha else UPLOAD
    if not local_sha:
        return DOWNLOAD
    if local_sha == server.sha256:
        return IN_SYNC
    if server.rev == state.rev:
        return UPLOAD  # nobody else uploaded since this device's last sync
    if state.rev > 0 and local_sha == state.sha256:
        return DOWNLOAD  # this device has not changed it since
    return CONFLICT  # both changed it (or this device never synced and has a save of its own)


# ---- the save folder ------------------------------------------------------------------------------
def wildcard_match(pattern, name):
    """'*' matches any run of characters, '/' included."""
    p = n = 0
    star, mark = -1, 0
    while n < len(name):
        if p < len(pattern) and pattern[p] == '*':
            star, mark = p, n
            p += 1
        elif p < len(pattern) and pattern[p] == name[n]:
            p += 1
            n += 1
        elif star >= 0:
            p = star + 1
            mark += 1
            n = mark
        else:
            return False
    while p < len(pattern) and pattern[p] == '*':
        p += 1
    return p == len(pattern)


def _skipped(rel, skip):
    return (len(rel) > 9 and rel.endswith('.sync-tmp')) or any(wildcard_match(pattern, rel) for pattern in skip)


def _list_folder(folder, skip):
    """(readable, [(name, path, stat)]): the save's files, names relative with '/' between folders."""
    if not folder or not os.path.isdir(folder):
        return True, []  # (no save yet)
    errors = []

    def error(failure):
        if not isinstance(failure, PermissionError):
            errors.append(failure)
    found = []
    for current, _dirs, names in os.walk(folder, onerror=error):
        for name in names:
            path = os.path.join(current, name)
            try:
                if not os.path.isfile(path):
                    continue
                info = os.stat(path)
            except OSError:
                continue
            rel = os.path.relpath(path, folder).replace(os.sep, '/').replace('\\', '/')
            if not _skipped(rel, skip):
                found.append((rel, path, info))
    return not errors, found


class LocalSave:
    def __init__(self):
        self.readable = True  # False: it cannot be read right now (asked again later)
        self.files = []       # [(name, bytes)]; empty: there is no save here
        self.keep = True      # False: nothing in it worth keeping
        self.when = ''        # its last change, local time
        self.error = ''       # not empty: this is no save (a folder far too big for one): touch nothing


def signature(folder, skip):
    """The save's files with their sizes and times: it changes when the game writes the save."""
    readable, found = _list_folder(folder, skip)
    return (readable, tuple(sorted((rel, info.st_size, info.st_mtime_ns) for rel, _path, info in found)))


def read_folder(folder, skip):
    save = LocalSave()
    readable, found = _list_folder(folder, skip)
    if not readable:
        save.readable = False
        return save
    total = sum(info.st_size for _rel, _path, info in found)
    if len(found) > MAX_SAVE_FILES or total > MAX_SAVE_BYTES:
        save.error = (f'{folder} holds {len(found)} files, {total >> 20} MB: too much for a save '
                      '(is it the right folder?)')
        return save
    for rel, path, _info in found:
        data = read_file(path)
        if data is None:
            save.readable = False  # (being replaced right now, or locked)
            return save
        save.files.append((rel, data))
    save.keep = bool(save.files)
    if save.files:
        save.when = time.strftime('%Y-%m-%d %H:%M', time.localtime(max(info.st_mtime for _r, _p, info in found)))
    return save


def install_folder(folder, skip, files):
    """(True, '') or (False, why): the server's files in place of the local save's; the local files the
    server's save lacks are deleted (names compared without ASCII case: on Windows "Save.bin" and
    "save.bin" are the same file)."""
    readable, before = _list_folder(folder, skip)
    if not readable:
        return False, f'cannot read {folder}'
    if len(before) > MAX_SAVE_FILES or len(files) > MAX_SAVE_FILES:
        return False, f'{folder} holds too many files to be a save'
    for name, data in files:
        if _skipped(name, skip):
            continue  # (not this device's to replace)
        path = os.path.join(folder, *name.split('/'))
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
        except OSError:
            pass
        if not write_file_atomic(path, data):
            return False, f'could not write {path}'
    kept = {name.encode('utf-8').lower() for name, _data in files}
    for rel, path, _info in before:
        if rel.encode('utf-8').lower() not in kept:
            try:
                os.remove(path)
            except OSError:
                pass
    return True, ''


# ---- the engine -----------------------------------------------------------------------------------
OFF, CHECKING, SYNCED, UPLOADING, DOWNLOADING, OFFLINE_PHASE, FAILED = (
    'off', 'checking', 'synced', 'uploading', 'downloading', 'offline', 'failed')
CONFLICT_PHASE = 'conflict'


class Setup:
    def __init__(self, user_dir, save_dir, game=GAME, set_=SET, skip=(), port_version='', note=None, log=None,
                 check_files=None, installed=None):
        self.user_dir, self.save_dir = str(user_dir), str(save_dir)
        self.game, self.set, self.skip, self.port_version = game, set_, list(skip), port_version
        self.note = note                # () -> str: what the upload's X-Note says
        self.log = log                  # (line) -> None; default: print '[sync] ...'
        self.check_files = check_files  # (files) -> '' or why this device must not use the server's save
        self.installed = installed      # (files, Revision or None) after the server's save went in place


class Status:
    def __init__(self):
        self.phase = OFF
        self.text = ''            # one line for the menu
        self.local_when = ''      # a conflict's two saves: this device's, last changed (local time)
        self.server_device = self.server_when = self.server_note = ''  # the server's newest
        self.server_rev = 0
        self.booted = False       # the game has its save: the server's can only come at the next start

    def copy(self):
        other = Status()
        other.__dict__.update(self.__dict__)
        return other


class _Local:
    def __init__(self):
        self.read = False   # False: could not be read (the game kept writing it, or an error)
        self.bundle = b''
        self.sha = ''       # '' when there is no save, or nothing in it worth keeping
        self.when = ''
        self.files = 0
        self.error = ''


def _kb(size):
    return f'{size / 1048576:.0f} MB' if size >= 10 << 20 else f'{size / 1024:.0f} KB'


def _from(revision):
    return (f'revision {revision.rev}, from {revision.device or "?"} at {local_time(revision.uploaded)}'
            + (f', {revision.note}' if revision.note else ''))


def _describe(local):
    if not local.read:
        return 'unreadable'
    if local.files == 0:
        return 'no save'
    if not local.sha:
        return 'nothing worth keeping'
    return (f'{local.files} file{"" if local.files == 1 else "s"}, {_kb(len(local.bundle))}'
            + (f', changed {local.when}' if local.when else ''))


class Sync:
    """One device's save sync (recomp_saves_sync.cpp's engine without its thread: each call does its
    work on the caller's thread; the callers decide which thread that is)."""

    def __init__(self, setup):
        self.setup = setup
        self.lock = threading.RLock()
        self._status = Status()
        self.on = False
        self.server = None
        self.state = State()
        self.server_head = Revision()  # a conflict's other side
        self.pending = False           # the server's save waits in save-sync/ for the next start
        self.next_retry = 0.0
        self.busy = False
        folder = Path(setup.user_dir) / 'save-sync'
        self.state_path = str(folder / f'{setup.game}-{setup.set}.json')
        self.backup_dir = str(folder / 'backups')
        self.pending_zip = str(folder / f'{setup.game}-{setup.set}.pending.zip')
        self.pending_meta = str(folder / f'{setup.game}-{setup.set}.pending.json')

    # -- the port's calls --
    def start(self, environ=os.environ):
        """False: sync stays off (no save_server.json, or it could not be read: status() says why)."""
        setup = self.setup
        if not setup.game or not setup.user_dir or not setup.save_dir:
            return False
        config_path = os.path.join(setup.user_dir, 'save_server.json')
        if not os.path.exists(config_path):
            return False  # (save sync is off: the menus show nothing of it)
        off = environ.get('RECOMP_SAVES_OFF', '')
        if off and off != '0':
            self.log('off for this run (RECOMP_SAVES_OFF)')
            return False
        config, why = load_config(config_path)
        if not config:
            self.log(f'{config_path}: {why}; save sync is off')
            with self.lock:
                self._status.phase, self._status.text = FAILED, f'Save sync is off: {config_path}: {why}.'
            return False
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
        except OSError:
            pass  # (writing the state then fails, and says so)
        self.state = load_state(self.state_path)
        self.server = Server(config, setup.port_version)
        self.log(f'on: server {config.url} as {config.device or "(unnamed device)"}; game {setup.game}, set '
                 f'{setup.set}, save {setup.save_dir}; last synced revision {self.state.rev}')
        with self.lock:
            self.on = True
            self._status.phase, self._status.text = CHECKING, 'Asking the save server...'
        return True

    def status(self):
        with self.lock:
            return self._status.copy()

    def boot(self):
        """The game reads its save now: a download is no longer put in place (it waits for the next start).
        Waits for a download that is being put in place."""
        with self.lock:
            self._status.booted = True

    def unboot(self):
        """The game has ended (a launcher's next Play is checked again)."""
        with self.lock:
            self._status.booted = False

    def log(self, line):
        if self.setup.log:
            self.setup.log(line)
        else:
            print(f'[sync] {line}', flush=True)

    # -- the local save --
    def _read_now(self):
        return read_folder(self.setup.save_dir, self.setup.skip)

    def read_local(self):
        """The save as it is now, read between the game's writes (its files the same before and after)."""
        local, save = _Local(), None
        for _attempt in range(60):
            before = signature(self.setup.save_dir, self.setup.skip)
            if before[0]:
                save = self._read_now()
                if save.readable and signature(self.setup.save_dir, self.setup.skip) == before:
                    local.read = True
                    break
            time.sleep(0.05)
        if not local.read:
            return local
        local.error = save.error
        if local.error:
            return local
        local.files = len(save.files)
        if save.files:
            local.bundle = make_bundle(save.files)
            if save.keep:
                local.sha = sha256_hex(local.bundle)
        local.when = save.when
        return local

    def _install_bundle(self, bundle, revision):
        """Backs the local save up, then puts the server's in its place. Before boot only."""
        files, why = read_bundle(bundle)
        if files is None:
            return False, why
        if not files:
            return False, 'the server\'s save is empty'
        if len(files) > MAX_SAVE_FILES:
            return False, 'the server\'s save has too many files to be one'
        if self.setup.check_files:
            why = self.setup.check_files(files)
            if why:
                return False, why
        current = self.read_local()
        if current.error:
            return False, current.error
        if current.read and current.files > 0:
            os.makedirs(self.backup_dir, exist_ok=True)
            prefix = f'{self.setup.game}-{self.setup.set}-'
            stamp = prefix + time.strftime('%Y%m%d-%H%M%S')
            name = f'{stamp}.zip'
            for n in range(2, 100):
                if not os.path.exists(os.path.join(self.backup_dir, name)):
                    break
                name = f'{stamp}-{n}.zip'
            path = os.path.join(self.backup_dir, name)
            if not write_file_atomic(path, current.bundle):
                return False, f'could not back up this device\'s save in {self.backup_dir}'
            backups = sorted(n for n in os.listdir(self.backup_dir) if n.startswith(prefix) and n.endswith('.zip'))
            for old in backups[:max(0, len(backups) - BACKUPS_KEPT)]:
                try:
                    os.remove(os.path.join(self.backup_dir, old))
                except OSError:
                    pass
            self.log(f'this device\'s save backed up as {path}')
        with self.lock:
            if self._status.booted:
                return False, 'the game has already started'
            done, why = install_folder(self.setup.save_dir, self.setup.skip, files)
            if done and self.setup.installed:
                self.setup.installed(files, revision)
            return done, why

    # -- results --
    def _set_status(self, phase, text):
        with self.lock:
            self._status.phase, self._status.text = phase, text

    def _synced(self, head, text):
        with self.lock:
            self.state = State(head.rev, head.sha256)
            if not save_state(self.state_path, self.state):
                self.log(f'could not write {self.state_path}')
            self._status.phase, self._status.text = SYNCED, text

    def _conflict(self, head, local):
        self.log(f'conflict: the server\'s save ({_from(head)}) and this device\'s ({_describe(local)}) both '
                 f'changed since revision {self.state.rev}')
        with self.lock:
            self.server_head = head
            s = self._status
            s.phase = CONFLICT_PHASE
            s.text = f'{head.device or "Another device"} and this device both changed the save since they last synced.'
            s.local_when, s.server_device, s.server_when = local.when, head.device, local_time(head.uploaded)
            s.server_note, s.server_rev = head.note, head.rev

    def _failed(self, status, why, doing):
        self.log(f'{doing}: {status} ({why})')
        if status == OFFLINE:
            with self.lock:
                self.next_retry = time.monotonic() + (RETRY_PLAYING if self._status.booted else RETRY_LAUNCHER)
            self._set_status(OFFLINE_PHASE, 'The save server is not reachable: this device\'s save is used, and '
                                            'goes up when the server is back.')
        else:
            self._set_status(FAILED, f'Save sync failed: {why}.')

    def _note(self):
        if not self.setup.note:
            return ''
        try:
            return (self.setup.note() or '')[:200]
        except Exception:  # noqa: BLE001 (a note is never worth a failed upload)
            return ''

    def _upload(self, local, base, force, why):
        self._set_status(UPLOADING, 'Uploading the save...')
        started = time.monotonic()
        status, head, failure = self.server.upload(self.setup.game, self.setup.set, local.bundle, base, force,
                                                   self._note())
        ms = int((time.monotonic() - started) * 1000)
        if status in (CREATED, UNCHANGED):
            self.log(f'{why}: uploaded as revision {head.rev} ({_kb(len(local.bundle))}, {status}, {ms} ms)'
                     + (', over the server\'s newer one' if force else ''))
            self._synced(head, f'Saved to the server at {local_time(utc_now())} (revision {head.rev}).')
        elif status == CONFLICT:
            self._conflict(head, local)
        else:
            self._failed(status, failure, why)

    def _download(self, head, why):
        self._set_status(DOWNLOADING, f'Downloading the save from {head.device or "the server"}...')
        started = time.monotonic()
        status, bundle, failure = self.server.download(self.setup.game, self.setup.set, head)
        ms = int((time.monotonic() - started) * 1000)
        if status != OK:
            self._failed(status, failure, 'download')
            return False
        done, failure = self._install_bundle(bundle, head)
        if not done:
            self.log(f'the server\'s save was not put in place: {failure}')
            self._set_status(FAILED, f'The server\'s save was not used: {failure}.')
            return False
        self.log(f'{why}: downloaded the server\'s save ({_from(head)}, {_kb(len(bundle))}, {ms} ms)')
        self._synced(head, f'Using the save from the server ({_from(head)}).')
        return True

    # -- the jobs --
    def _job(self, work):
        with self.lock:
            if not self.on or self.busy:
                return False
            self.busy = True
        try:
            work()
        finally:
            with self.lock:
                self.busy = False
        return True

    def check(self):
        """Before the game starts: what the server has against what this device has (download, upload, or
        a conflict for the player). False when it did not run (off, busy, or the game has its save)."""
        if self.status().booted:
            return False
        return self._job(self._check)

    def _check(self):
        self._apply_pending()
        with self.lock:
            self.state = load_state(self.state_path)  # (another process, the game's, may have synced since)
        self._set_status(CHECKING, 'Asking the save server...')
        started = time.monotonic()
        status, head, why = self.server.head(self.setup.game, self.setup.set)
        ms = int((time.monotonic() - started) * 1000)
        local = self.read_local()
        if status not in (OK, NOT_FOUND):
            self._failed(status, why, 'start check')
            return
        if local.error:
            self.log(f'start check: {local.error}; save sync stops')
            self._set_status(FAILED, f'Save sync is off: {local.error}.')
            return
        if not local.read:
            self.log('start check: this device\'s save could not be read; asked again in a moment')
            with self.lock:
                self.next_retry = time.monotonic() + 2
                self._status.phase, self._status.text = OFFLINE_PHASE, 'Reading this device\'s save...'
            return
        server = head if status == OK else None
        action = plan(local.sha, self.state, server)
        self.log(f'start check ({ms} ms): server {_from(head) if server else "has none"}; this device '
                 f'{_describe(local)}, last synced revision {self.state.rev} -> {action}')
        if action == NOTHING:
            self._set_status(SYNCED, 'Nothing saved yet, here or on the server.')
        elif action == IN_SYNC:
            self._synced(head, f'Up to date with the server ({_from(head)}).')
        elif action == UPLOAD:
            self._upload(local, self.state.rev if server else 0, False, 'start check')
        elif action == DOWNLOAD:
            if self.status().booted:  # (the check outlasted the game's wait for it)
                self.log('the game started before the download: the server\'s save waits for the next start')
                self._set_status(SYNCED, f'The server has a newer save ({_from(head)}): it is used from the next '
                                         'start.')
            else:
                self._download(head, 'start check')
        else:
            self._conflict(head, local)

    def sync_played(self, quitting=False):
        """During play (and at the end): a save the game changed goes up."""
        return self._job(lambda: self._sync_played(quitting))

    def _sync_played(self, quitting):
        with self.lock:
            if self._status.phase == CONFLICT_PHASE:
                return  # the player picks first (the launcher's Save sync, or the next start)
            if self.pending:
                return  # (the server's save replaces this one at the next start)
            if quitting and self._status.phase == OFFLINE_PHASE:
                self.log('quitting while the server is not reachable: the save goes up at the next start')
                return
            # (another process of this device, the launcher's or a restarted game's, may have synced since)
            self.state = load_state(self.state_path)
        local = self.read_local()
        if local.error:
            self._set_status(FAILED, f'Save sync is off: {local.error}.')
            return
        with self.lock:
            if not local.read or not local.sha:
                return
            if local.sha == self.state.sha256 and self._status.phase not in (OFFLINE_PHASE, FAILED):
                return
        self._upload(local, self.state.rev, False, 'quitting' if quitting else 'save written')

    def keep_local(self):
        """The conflict's answer "Keep this device's save": it goes up as the newest."""
        if self.status().phase != CONFLICT_PHASE:
            return False
        return self._job(self._keep_local)

    def _keep_local(self):
        local = self.read_local()
        if local.error:
            self._set_status(FAILED, f'Save sync is off: {local.error}.')
            return
        if not local.read or not local.sha:
            self._set_status(FAILED, 'This device has no save to keep.')
            return
        with self.lock:
            base = self.server_head.rev if self.server_head.rev > 0 else self.state.rev
        self.log('conflict: the player kept this device\'s save')
        self._upload(local, base, True, 'kept this device\'s save')

    def use_server(self):
        """The conflict's answer "Use the server's save": it replaces this device's before the game starts,
        or once the game has its save, at the next start."""
        if self.status().phase != CONFLICT_PHASE or self.pending:
            return False
        return self._job(self._use_server)

    def _use_server(self):
        with self.lock:
            head, booted = self.server_head, self._status.booted
        self.log(f'conflict: the player chose the server\'s save ({_from(head)})'
                 + (', for the next start' if booted else ''))
        if not booted:
            self._download(head, 'chose the server\'s save')
            return
        # the game has its save already: the server's waits in save-sync/ and takes its place at the next start
        self._set_status(DOWNLOADING, f'Downloading the save from {head.device or "the server"}...')
        status, bundle, why = self.server.download(self.setup.game, self.setup.set, head)
        if status == OK and not (write_file_atomic(self.pending_zip, bundle)
                                 and save_state(self.pending_meta, State(head.rev, head.sha256))):
            why = f'could not write {self.pending_zip}'
            status = ERROR
        if status != OK:
            self.log(f'the server\'s save was not kept for the next start: {why}')
            self._set_status(CONFLICT_PHASE, f'The server\'s save could not be downloaded ({why}). Pick again, or '
                                             'start the game again later.')
            return
        self.log(f'the server\'s save ({_from(head)}, {_kb(len(bundle))}) replaces this device\'s at the next start')
        with self.lock:
            self.pending = True
            self._status.phase = SYNCED
            self._status.text = (f'The server\'s save ({_from(head)}) replaces this device\'s at the next start: quit '
                                 'and start the game again.')

    def _apply_pending(self):
        """The server's save the player chose during the last session goes in place (before boot)."""
        if not os.path.exists(self.pending_zip):
            return
        meta = load_state(self.pending_meta)
        bundle = read_file(self.pending_zip)
        if bundle is None or meta.rev <= 0:
            why = 'it cannot be read'
        elif sha256_hex(bundle) != meta.sha256:
            why = 'it is damaged'
        else:
            done, why = self._install_bundle(bundle, None)
            if done:
                with self.lock:
                    self.state = meta
                    if not save_state(self.state_path, self.state):
                        self.log(f'could not write {self.state_path}')
                    self.pending = False
        if not why:
            self.log(f'the server\'s save chosen last time (revision {meta.rev}) is in place')
        else:
            self.log(f'the server\'s save chosen last time was not put in place: {why}')
        for path in (self.pending_zip, self.pending_meta):
            try:
                os.remove(path)
            except OSError:
                pass

    def retry(self):
        """A menu's "Try again" after Offline or Failed: asks the server again now."""
        status = self.status()
        if status.phase == CONFLICT_PHASE:
            return False
        return self.sync_played(False) if status.booted else self.check()

    def retry_due(self):
        """Offline before the game starts, and time to ask the server again."""
        with self.lock:
            return (self.on and not self.busy and not self._status.booted and self._status.phase == OFFLINE_PHASE
                    and time.monotonic() >= self.next_retry)


# ---- this port ------------------------------------------------------------------------------------
def private(line):
    """The line with the home folder as ~ (players attach the log as it is)."""
    home = str(Path.home())
    return line.replace(home, '~') if len(home) > 3 else line


def port_log(line):
    """A "[sync] ..." line in the game's log (run.py's output is user/last_run.log), written whole: the
    sync's threads and the main one write there at the same time."""
    out = sys.stdout
    if out:
        out.write(f'[sync] {private(line)}\n')
        out.flush()


def test_marker(environ):
    """The test run's marker that keeps sync off, or None."""
    return next((name for name in TEST_MARKERS if environ.get(name, '') not in ('', '0')), None)


def user_folder(environ, data):
    """The game's user folder (run.py's --user): MT_USER_DIR, else <data>/user."""
    return Path(environ.get('MT_USER_DIR') or Path(data) / 'user').resolve()


def save_versions(game_version):
    """The newest DATA.BIN version a game of this version reads (+8 in its header: 1 from 01.00, 2 from
    01.01), or None when unknown."""
    return {'01.00': 1, '01.01': 2}.get(game_version or '')


def save_version_problem(files, title_id, game_version):
    """Why this game cannot use the server's save ('' when it can): a 01.00 game rejects a 01.01 save ("no
    save found") and would start a new one."""
    newest = save_versions(game_version)
    if not newest or not title_id:
        return ''
    for name, data in files:
        parts = name.split('/')
        if len(parts) >= 4 and parts[1] == title_id and parts[-1] == 'DATA.BIN' and len(data) >= 12:
            version = struct.unpack_from('<I', data, 8)[0]
            if version > newest:
                return (f'it was made by version 01.0{version - 1} of the game ({name}), which this game folder\'s '
                        f'version {game_version} cannot load')
    return ''


def for_port(environ, data, log=None, port_version='', game=None):
    """This port's Sync: the saves in <user>/savedata (trophies.dat and savedata_backups stay out), off
    unless <user>/save_server.json exists, and in test runs. `game`: (title id, version) of the game
    folder, for the save version check and the upload's note."""
    user = user_folder(environ, data)
    save_dir = user / 'savedata'
    title_id, version = game or (None, None)

    def installed(files, revision):
        """The downloaded files dated when their revision was uploaded: the game's save list shows
        param.bin's date as the save's."""
        seconds = utc_seconds(revision.uploaded) if revision else None
        if seconds is None:
            return
        for name, _data in files:
            try:
                os.utime(os.path.join(save_dir, *name.split('/')), (seconds, seconds))
            except OSError:
                pass

    from game_release import release_name
    note = f'{release_name(title_id)} {version}' if title_id and version else ''  # "CUSA02046 (US) 01.01"
    setup = Setup(user, save_dir, port_version=f'Minus Two {port_version}'.strip(), log=log or port_log,
                  note=(lambda: note) if note else None,
                  check_files=lambda files: save_version_problem(files, title_id, version), installed=installed)
    sync = Sync(setup)
    if not (user / 'save_server.json').exists():
        return sync
    marker = test_marker(environ)
    if marker:
        sync.log(f'off for this run ({marker}: a test run)')
        return sync
    sync.start(environ)
    return sync


class Session:
    """run.py's save sync for one start of the game: the check on a thread while the game image is
    prepared, the wait for it before the game starts, uploads while the game plays (once its save files
    have not changed for QUIET seconds) and the last one when it ends. The game process itself knows
    nothing of it.

    Another run.py of this device may take over (the in-game restart: on Linux the game replaces itself
    with the new run.py while this one still waits for it): only the newest one, named in
    save-sync/<game>-<set>.owner, syncs."""

    def __init__(self, sync):
        self.sync = sync
        self.check_thread = self.watch_thread = None
        self.stop = threading.Event()
        self.owner_path = os.path.join(os.path.dirname(sync.state_path), f'{sync.setup.game}-{sync.setup.set}.owner')
        if sync.on:
            write_file_atomic(self.owner_path, str(os.getpid()).encode())

    def owner(self):
        return read_file(self.owner_path) == str(os.getpid()).encode()

    def begin(self):
        """The start check, on a thread (the caller goes on preparing the game)."""
        if self.sync.on:
            self.check_thread = threading.Thread(target=self.sync.check, name='save-sync-check')
            self.check_thread.start()

    def before_boot(self):
        """Right before the game starts: waits a few seconds at most for the check."""
        if not self.sync.on:
            return
        started = time.monotonic()
        if self.check_thread:
            self.check_thread.join(BOOT_WAIT)
        done = not (self.check_thread and self.check_thread.is_alive())
        self.sync.boot()
        status = self.sync.status()
        self.sync.log(f'the game starts (waited {int((time.monotonic() - started) * 1000)} ms'
                      f'{"" if done else ", the check was not done"}): {status.text}')
        if status.phase == CONFLICT_PHASE:
            self.sync.log('this device\'s save is used and nothing goes up until the launcher\'s Play page (Save '
                          'sync) asks which save to keep')

    def playing(self):
        """The game runs: its saves go up as it writes them."""
        if self.sync.on:
            self.watch_thread = threading.Thread(target=self._watch, name='save-sync-watch', daemon=True)
            self.watch_thread.start()

    def _watch(self):
        sync, setup = self.sync, self.sync.setup
        if self.check_thread:
            self.check_thread.join()
        seen = candidate = signature(setup.save_dir, setup.skip)
        since = time.monotonic()
        while not self.stop.wait(1.0):
            now_sig = signature(setup.save_dir, setup.skip)
            if now_sig != candidate:
                candidate, since = now_sig, time.monotonic()
            written = now_sig != seen and now_sig[0]
            quiet = time.monotonic() - since >= QUIET
            with sync.lock:
                retry = sync.status().phase == OFFLINE_PHASE and time.monotonic() >= sync.next_retry
                if retry:
                    sync.next_retry = time.monotonic() + RETRY_PLAYING
            if (written and quiet) or retry:
                seen = now_sig  # (whatever the upload finds: no retry before the next write)
                if self.owner():
                    sync.sync_played(False)

    def finished(self):
        """The game has ended: a save it changed goes up (a few seconds at most)."""
        if not self.sync.on:
            return
        self.stop.set()
        if self.check_thread:
            self.check_thread.join()
        last = None
        if self.watch_thread:
            self.watch_thread.join(FINISH_WAIT)
            if self.watch_thread.is_alive():
                last = self.watch_thread  # (still uploading a save written during play)
        if not last:
            if not self.owner():
                return  # (a newer run.py of this device took over)
            last = threading.Thread(target=self.sync.sync_played, args=(True,), name='save-sync-finish',
                                    daemon=True)
            last.start()
            last.join(FINISH_WAIT)
        if last.is_alive():
            self.sync.log('the game ended before the last upload finished: it goes up at the next start')
