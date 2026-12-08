"""scripts/save_sync.py: bundles, the start check's rules and the save folder (always), and two devices taking
turns against a recomp-saves server on 127.0.0.1 when RECOMP_SAVES_SERVER names its recomp_saves.py (the
recomp-saves project's server/recomp_saves.py), as that project's client/test/run_test.sh does."""
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import zipfile
import zlib

import paths  # noqa: F401  (puts scripts/ on sys.path)
import save_sync

SAVE = '1/CUSA02046/SAVEDATA00/DATA.BIN'


def data_bin(text, version=2):
    """A stand-in DATA.BIN: the header's save version at +8, then the text."""
    return struct.pack('<IIII', 0, 1, version, 0) + text.encode()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


class BundleTest(unittest.TestCase):
    def test_same_files_same_bytes(self):
        files = [('b.bin', b'2' * 100), ('a/x.bin', b'1'), ('a/\u00e9.bin', b'3')]
        bundle = save_sync.make_bundle(files)
        self.assertEqual(bundle, save_sync.make_bundle(list(reversed(files))))
        with zipfile.ZipFile(__import__('io').BytesIO(bundle)) as z:
            self.assertEqual(z.namelist(), ['a/x.bin', 'a/\u00e9.bin', 'b.bin'])
            for info in z.infolist():
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
                self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertTrue(info.flag_bits & 0x800)
                self.assertEqual(info.extra, b'')
            self.assertEqual(z.read('b.bin'), b'2' * 100)
        self.assertEqual(save_sync.read_bundle(bundle), (sorted(files, key=lambda f: f[0].encode()), ''))

    def test_empty_bundle(self):
        self.assertEqual(save_sync.read_bundle(save_sync.make_bundle([])), ([], ''))

    def test_refuses_other_zips(self):
        buffer = __import__('io').BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('a.bin', b'x' * 1000)
        files, why = save_sync.read_bundle(buffer.getvalue())
        self.assertIsNone(files)
        self.assertIn('compressed', why)
        for name in ('../evil', 'a/../b', '/abs', 'c:x', 'a\\b', 'a//b'):
            files, why = save_sync.read_bundle(save_sync.make_bundle([(name, b'x')]))
            self.assertIsNone(files, name)
            self.assertIn('not allowed', why)
        bundle = bytearray(save_sync.make_bundle([('a.bin', b'abc')]))
        bundle[30 + len('a.bin')] ^= 1  # the data
        self.assertIn('CRC', save_sync.read_bundle(bytes(bundle))[1])
        self.assertIn('too short', save_sync.read_bundle(b'PK')[1])
        self.assertIn('no zip directory', save_sync.read_bundle(b'x' * 100)[1])


class PlanTest(unittest.TestCase):
    def test_rules(self):
        plan, State, rev = save_sync.plan, save_sync.State, save_sync.Revision
        server = rev({'rev': 5, 'sha256': 's5'})
        self.assertEqual(plan('', State(), None), save_sync.NOTHING)
        self.assertEqual(plan('l', State(), None), save_sync.UPLOAD)
        self.assertEqual(plan('', State(3, 's3'), server), save_sync.DOWNLOAD)
        self.assertEqual(plan('s5', State(3, 's3'), server), save_sync.IN_SYNC)
        self.assertEqual(plan('l', State(5, 's5'), server), save_sync.UPLOAD)
        self.assertEqual(plan('s3', State(3, 's3'), server), save_sync.DOWNLOAD)
        self.assertEqual(plan('l', State(3, 's3'), server), save_sync.CONFLICT)
        self.assertEqual(plan('l', State(), server), save_sync.CONFLICT)

    def test_wildcards(self):
        match = save_sync.wildcard_match
        self.assertTrue(match('*.bak', 'a/b.bak'))
        self.assertTrue(match('cache/*', 'cache/x/y'))
        self.assertTrue(match('a*b*c', 'aXbYc'))
        self.assertFalse(match('*.bak', 'a.bakx'))
        self.assertFalse(match('a', 'ab'))
        self.assertTrue(match('*', ''))

    def test_times(self):
        self.assertEqual(save_sync.utc_seconds('1970-01-02T00:00:01Z'), 86401)
        self.assertEqual(save_sync.local_time('not a time'), 'not a time')
        self.assertRegex(save_sync.utc_now(), r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')


class FolderTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_read_and_install(self):
        save = self.root / 'savedata'
        write(save / 'a.bin', 'a')
        write(save / 'Sub' / 'b.bin', 'b')
        write(save / 'skip.tmp', 'junk')
        write(save / 'c.bin.sync-tmp', 'half')
        local = save_sync.read_folder(str(save), ['*.tmp'])
        self.assertEqual(sorted(local.files), [('Sub/b.bin', b'b'), ('a.bin', b'a')])
        self.assertTrue(local.when)
        done, why = save_sync.install_folder(str(save), ['*.tmp'], [('A.BIN', b'new'), ('x/y.bin', b'y'),
                                                                     ('skip.tmp', b'theirs')])
        self.assertTrue(done, why)
        self.assertEqual((save / 'x' / 'y.bin').read_bytes(), b'y')
        self.assertFalse((save / 'Sub' / 'b.bin').exists())   # not in the server's save
        self.assertEqual((save / 'skip.tmp').read_text(), 'junk')  # skipped: this device's own
        names = sorted(p.name for p in save.iterdir() if p.is_file())
        self.assertIn('A.BIN' if 'A.BIN' in names else 'a.bin', names)  # (one file on Windows, case folded)

    def test_too_big_folder_is_never_touched(self):
        save = self.root / 'big'
        for i in range(save_sync.MAX_SAVE_FILES + 1):
            write(save / f'f{i}', '')
        local = save_sync.read_folder(str(save), [])
        self.assertIn('too much for a save', local.error)
        self.assertEqual(local.files, [])
        done, why = save_sync.install_folder(str(save), [], [('other', b'x')])
        self.assertFalse(done)
        self.assertTrue((save / 'f0').exists())
        self.assertFalse((save / 'other').exists())

    def test_save_version(self):
        problem = save_sync.save_version_problem
        files = [(SAVE, data_bin('x', 2)), ('1/CUSA02058/SAVEDATA00/DATA.BIN', data_bin('y', 9))]
        self.assertEqual(problem(files, 'CUSA02046', '01.01'), '')
        self.assertIn('01.01', problem(files, 'CUSA02046', '01.00'))
        self.assertEqual(problem(files, 'CUSA02046', None), '')

    def test_off(self):
        user = self.root / 'user'
        self.assertFalse(save_sync.for_port({}, self.root, log=lambda line: None).on)  # no save_server.json
        write(user / 'save_server.json', json.dumps({'url': 'http://127.0.0.1:9', 'token': 't'}))
        lines = []
        for marker in ('MT_PAD_FILE', 'MT_WINDOW_BACKGROUND', 'MT_TIMEOUT', 'RECOMP_SAVES_OFF'):
            sync = save_sync.for_port({marker: '1'}, self.root, log=lines.append)
            self.assertFalse(sync.on, marker)
            self.assertEqual(sync.status().phase, 'off')
        self.assertTrue(save_sync.for_port({'MT_TIMEOUT': '0'}, self.root, log=lines.append).on)
        write(user / 'save_server.json', '{"url": "ftp://x"}')
        sync = save_sync.for_port({}, self.root, log=lines.append)
        self.assertFalse(sync.on)
        self.assertEqual(sync.status().phase, 'failed')
        self.assertIn('"url"', sync.status().text)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


@unittest.skipUnless(os.environ.get('RECOMP_SAVES_SERVER'), 'RECOMP_SAVES_SERVER names no recomp_saves.py')
class ServerTest(unittest.TestCase):
    """Two devices, "pc" and "deck", each with its own data folder, as run_test.sh plays them."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        server = [sys.executable, '-I', os.environ['RECOMP_SAVES_SERVER'], '--data', str(cls.root / 'server')]
        cls.port = free_port()
        cls.url = f'http://127.0.0.1:{cls.port}'
        cls.tokens = {name: subprocess.run([*server, 'add-device', name], capture_output=True, text=True,
                                           check=True).stdout.strip() for name in ('pc', 'deck')}
        cls.server_log = open(cls.root / 'server.log', 'wb')
        cls.server = subprocess.Popen([*server, 'serve', '--host', '127.0.0.1', '--port', str(cls.port)],
                                      stderr=cls.server_log)
        for _ in range(100):
            try:
                urllib.request.urlopen(f'{cls.url}/v1/ping', timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        for name in ('pc', 'deck'):
            cls.config(name)

    @classmethod
    def tearDownClass(cls):
        cls.server.kill()
        cls.server.wait()
        cls.server_log.close()
        cls.temp.cleanup()

    @classmethod
    def config(cls, device, url=None, token=None):
        write(cls.root / device / 'user' / 'save_server.json',
              json.dumps({'url': url or cls.url, 'token': token or cls.tokens[device], 'device': device}))

    def device(self, name, version='01.01'):
        """A fresh start of the launcher or run.py on `name`: its Sync, after the start check."""
        self.lines = []
        sync = save_sync.for_port({}, self.root / name, log=self.lines.append, port_version='9.9',
                                  game=('CUSA02046', version))
        self.assertTrue(sync.on, self.lines)
        return sync

    def checked(self, name, phase, version='01.01'):
        sync = self.device(name, version)
        sync.check()
        self.assertEqual(sync.status().phase, phase, (sync.status().text, self.lines))
        return sync

    def save(self, name):
        return self.root / name / 'user' / 'savedata'

    def rev(self, name):
        return save_sync.load_state(self.root / name / 'user' / 'save-sync' / 'minustwo-saves.json').rev

    def backups(self, name):
        folder = self.root / name / 'user' / 'save-sync' / 'backups'
        return len(list(folder.iterdir())) if folder.is_dir() else 0

    def head(self):
        request = urllib.request.Request(f'{self.url}/v1/saves/minustwo/saves?limit=1',
                                         headers={'Authorization': f'Bearer {self.tokens["pc"]}'})
        with urllib.request.urlopen(request) as response:
            return json.load(response)['head']

    def test_two_devices(self):
        pc, deck = 'pc', 'deck'
        write(self.save(pc) / SAVE, data_bin('A1'))
        write(self.root / pc / 'user' / 'trophies.dat', 'trophies')
        self.checked(pc, 'synced')                                   # the first device uploads
        self.assertEqual(self.rev(pc), 1)
        head = self.head()
        self.assertEqual((head['port_version'], head['note'], head['device']),
                         ('Minus Two 9.9', 'CUSA02046 (US) 01.01', 'pc'))
        self.checked(deck, 'synced')                                 # the other downloads it
        self.assertEqual((self.save(deck) / SAVE).read_bytes(), data_bin('A1'))
        self.assertFalse((self.root / deck / 'user' / 'trophies.dat').exists())
        self.assertEqual(self.backups(deck), 0)
        self.assertEqual(int((self.save(deck) / SAVE).stat().st_mtime), save_sync.utc_seconds(head['uploaded']))

        # the deck plays and saves twice, uploaded once its files are quiet; the PC downloads that
        sync = self.device(deck)
        session = save_sync.Session(sync)
        session.begin()
        session.before_boot()
        session.playing()
        write(self.save(deck) / SAVE, data_bin('B2'))
        write(self.save(deck) / '1/CUSA02046/SAVEDATA00.sce_sys/param.bin', 'param')
        for _ in range(100):
            if self.rev(deck) == 2:
                break
            time.sleep(0.1)
        self.assertEqual(self.rev(deck), 2, self.lines)
        session.finished()
        self.assertEqual(self.rev(deck), 2)
        self.checked(pc, 'synced')
        self.assertEqual((self.save(pc) / SAVE).read_bytes(), data_bin('B2'))
        self.assertEqual(self.backups(pc), 1)

        # both play without syncing: a conflict, which the PC settles by keeping its own
        write(self.save(pc) / SAVE, data_bin('A3'))
        write(self.save(deck) / SAVE, data_bin('B3'))
        self.checked(deck, 'synced')
        self.assertEqual(self.rev(deck), 3)
        sync = self.checked(pc, 'conflict')
        status = sync.status()
        self.assertEqual((status.server_device, status.server_rev, status.server_note), ('deck', 3, 'CUSA02046 (US) 01.01'))
        self.assertTrue(status.local_when)
        sync.keep_local()
        self.assertEqual((sync.status().phase, self.rev(pc)), ('synced', 4))
        self.checked(deck, 'synced')
        self.assertEqual((self.save(deck) / SAVE).read_bytes(), data_bin('A3'))

        # a conflict settled the other way, before the game starts
        write(self.save(pc) / SAVE, data_bin('A5'))
        write(self.save(deck) / SAVE, data_bin('B5'))
        self.checked(pc, 'synced')
        sync = self.checked(deck, 'conflict')
        sync.use_server()
        self.assertEqual((sync.status().phase, self.rev(deck)), ('synced', 5))
        self.assertEqual((self.save(deck) / SAVE).read_bytes(), data_bin('A5'))

        # a file the other device deleted goes away here too
        (self.save(deck) / '1/CUSA02046/SAVEDATA00.sce_sys/param.bin').unlink()
        self.checked(deck, 'synced')
        self.checked(pc, 'synced')
        self.assertFalse((self.save(pc) / '1/CUSA02046/SAVEDATA00.sce_sys/param.bin').exists())
        self.assertEqual(self.rev(pc), 6)

        # a conflict left open at a start without a window: this device's save is played and nothing goes up
        write(self.save(pc) / SAVE, data_bin('A7'))
        write(self.save(deck) / SAVE, data_bin('B7'))
        self.checked(deck, 'synced')
        sync = self.device(pc)
        session = save_sync.Session(sync)
        session.begin()
        session.before_boot()
        self.assertEqual(sync.status().phase, 'conflict')
        session.playing()
        write(self.save(pc) / SAVE, data_bin('A8'))
        time.sleep(save_sync.QUIET + 2)
        session.finished()
        self.assertEqual((self.head()['rev'], self.rev(pc)), (7, 6))
        # the server's save chosen once the game has its save: it replaces this one at the next start
        sync.use_server()
        self.assertEqual(sync.status().phase, 'synced')
        self.assertIn('next start', sync.status().text)
        self.assertEqual((self.save(pc) / SAVE).read_bytes(), data_bin('A8'))
        self.checked(pc, 'synced')
        self.assertEqual(((self.save(pc) / SAVE).read_bytes(), self.rev(pc)), (data_bin('B7'), 7))

        # the server is away: this device's save is used; the next start uploads it
        self.config(pc, url='http://127.0.0.1:9')
        write(self.save(pc) / SAVE, data_bin('A9'))
        self.checked(pc, 'offline')
        self.config(pc)
        self.checked(pc, 'synced')
        self.assertEqual(self.rev(pc), 8)

        # a game folder of version 01.00 does not take a 01.01 save
        write(self.save(deck) / SAVE, data_bin('old', 1))
        sync = self.checked(deck, 'conflict', version='01.00')
        sync.use_server()
        self.assertEqual(sync.status().phase, 'failed')
        self.assertIn('01.00 cannot load', sync.status().text)
        self.assertEqual((self.save(deck) / SAVE).read_bytes(), data_bin('old', 1))

        # an upload started by an older run.py that a newer one took over: nothing goes up
        write(self.save(pc) / SAVE, data_bin('A9'))
        session = save_sync.Session(self.device(pc))
        session.begin()
        session.before_boot()
        write(Path(session.owner_path), '1')
        write(self.save(pc) / SAVE, data_bin('A10'))
        session.finished()
        self.assertEqual(self.rev(pc), 8)

        # a wrong token: failed, and says why
        self.config(pc, token='nope')
        sync = self.checked(pc, 'failed')
        self.assertIn('token', sync.status().text)
        self.config(pc)

    def test_too_big_folder(self):
        self.config('big', token=self.tokens['pc'])
        for i in range(save_sync.MAX_SAVE_FILES + 1):
            write(self.save('big') / f'f{i}', '')
        sync = self.checked('big', 'failed')
        self.assertIn('too much for a save', sync.status().text)


class CrcTest(unittest.TestCase):
    def test_zlib_crc_is_zip_crc(self):
        self.assertEqual(zlib.crc32(b'123456789'), 0xCBF43926)


if __name__ == '__main__':
    unittest.main()
