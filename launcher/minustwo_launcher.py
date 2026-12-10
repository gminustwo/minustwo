#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Minus Two launcher: chooses the GODZILLA game folder, keeps the settings and starts the game.

    python launcher/minustwo_launcher.py            the window
    python launcher/minustwo_launcher.py --play     the game with the saved settings, no window
    python launcher/minustwo_launcher.py --play --game <folder>   the same, with this GODZILLA folder
    python launcher/minustwo_launcher.py --prepare [--game <folder>]   only the game image steps, with progress lines

Frozen into MinusTwo.exe (packaging/windows/package.sh), the same program also runs run.py
(--run) and the preparation scripts (--script <path> ...), so players need no Python.
Launcher settings are kept in settings.json, the game's display and input settings in
minustwo.ini (the in-game menu, Insert or R3+L2, changes the same file).
"""
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import threading
import time

FROZEN = getattr(sys, 'frozen', False)


def port_folder():
    """The port's files (run.py, scripts, bin/): the source tree, else the frozen launcher's folder, which
    in MinusTwo.app (packaging/macos/package.sh) is Contents/Resources (Contents/MacOS holds only code)."""
    if not FROZEN:
        return Path(__file__).resolve().parent.parent
    here = Path(sys.executable).resolve().parent
    if sys.platform == 'darwin' and here.name == 'MacOS' and (here.parent / 'Resources' / 'run.py').is_file():
        return here.parent / 'Resources'
    return here


PORT = port_folder()
# The port's Python modules (scripts/): the game image steps, settings files and the game's releases.
sys.path.insert(0, str(PORT / 'scripts'))
import game_release  # noqa: E402
# RecompLauncher keeps a game's saves, settings and logs in its own folder for the game ({data}, passed as
# RECOMPLAUNCHER_DATA); an MT_DATA_DIR the player sets still wins.
if os.environ.get('RECOMPLAUNCHER_DATA') and not os.environ.get('MT_DATA_DIR'):
    os.environ['MT_DATA_DIR'] = os.environ['RECOMPLAUNCHER_DATA']
if FROZEN and sys.platform == 'darwin':
    # An app bundle is not written into: saves, settings, mods and the prepared game go to Application
    # Support (run.py, started by this program, inherits the folder).
    os.environ.setdefault('MT_DATA_DIR', str(Path.home() / 'Library' / 'Application Support' / 'MinusTwo'))
    Path(os.environ['MT_DATA_DIR']).mkdir(parents=True, exist_ok=True)
DATA = Path(os.environ.get('MT_DATA_DIR', PORT))
SETTINGS = DATA / 'settings.json'
INI = DATA / 'minustwo.ini'
LOG = DATA / 'user' / 'last_run.log'
# This build of the port. A GitHub release is an update when its tag (v0.2.0) holds a higher version.
VERSION = '1.5'
# The GitHub repository (owner/name, public) whose releases are this port's updates; empty: no update check.
GITHUB_REPO = 'gminustwo/minustwo'
UPDATE_DIR = Path(tempfile.gettempdir()) / 'minustwo-update'
# The page and window an update's restart opens again (written just before it, read once).
RESUME = DATA / 'resume.json'
# macOS: the apps an update replaces, side by side in the installation folder (Play MinusTwo.app only when
# the player kept it there).
MAC_APPS = ('MinusTwo.app', 'Play MinusTwo.app')
# The release file of this system: the Windows zip, the macOS zip (MinusTwo.app), the Linux AppImage (Steam
# Deck). By name: a release holds both zips.
PACKAGE_SUFFIX = {'win32': '-windows.zip', 'darwin': '-macos.zip'}.get(sys.platform, '.appimage')
# Never copied over an installation by an update (the package does not hold them either).
USER_FILES = ('user', 'out', 'cache', 'mods', 'minustwo.ini', 'settings.json', 'mods.json', 'mods_presets.json',
              'patches.json', 'last_run.log', 'fsr4_shaders', 'nvngx_dlss*.dll')
# GODZILLA's releases (scripts/game_release.py): the US one and the European one.
TITLE_IDS = tuple(game_release.RELEASES)
# Stage files of the base game that its 01.01 update does not hold.
BASE_GAME_FILES = ('ch01a_00.pac', 'map10.pac')
DISPLAY_MODES = (('Windowed', 'windowed'), ('Borderless', 'borderless'), ('Fullscreen', 'fullscreen'))
FPS_LIMITS = (('60 (the game\'s own)', '60'), ('30', '30'), ('Unlimited', '0'))
# The keyboard's PS4 buttons and their default keys (src/runtime_pad.c key_map); MT_KEY_MAP carries changes.
KEYS = (('move_up', 'Walk forward', 'W'), ('move_down', 'Walk back', 'S'), ('move_left', 'Walk left', 'A'),
        ('move_right', 'Walk right', 'D'), ('l1', 'Turn left (L1)', 'Q'), ('r1', 'Turn right (R1)', 'E'),
        ('square', 'Normal attack (Square)', 'Mouse Left'), ('triangle', 'Strong attack (Triangle)', 'Mouse Right'),
        ('cross', 'Cross', 'Space'), ('circle', 'Circle', 'Left Shift'), ('l2', 'L2', 'R'), ('r2', 'R2', 'F'),
        ('l3', 'L3', 'Z'), ('r3', 'R3', 'C'), ('options', 'Options (pause)', 'Return'),
        ('touchpad', 'Touchpad', 'Tab'), ('up', 'D-pad up', 'I'), ('down', 'D-pad down', 'K'),
        ('left', 'D-pad left', 'J'), ('right', 'D-pad right', 'L'), ('look_up', 'Camera up', 'Up'),
        ('look_down', 'Camera down', 'Down'), ('look_left', 'Camera left', 'Left'), ('look_right', 'Camera right', 'Right'))
DEFAULTS = {'game_dir': '', 'language': '1', 'unlock_addons': True, 'keys': {}, 'mods_enabled': True,
            'check_updates': True, 'skip_logos': False, 'skip_movie': False, 'skip_tutorial': False,
            'online_server': '', 'online_user': '', 'online_password': '', 'online_email': '',
            'online_group': '', 'online_secret': ''}
# The Game page's startup options: a setting, its built-in patch (patches/CUSA02046.xml), the label and the hint.
STARTUP_PATCHES = (
    ('skip_logos', 'Skip startup logos', 'Skip the logos',
     'No publisher and studio logos after the save data notices.'),
    ('skip_movie', 'Skip opening movie', 'Skip the opening movie',
     'The title screen at once (the movie still plays when the title screen is left alone).'),
    ('skip_tutorial', 'Skip tutorial', 'Skip the tutorial',
     'New games skip the 1954 tutorial stage; it stays in the God of Destruction menu.'))
# The Game page's cheats, kept in minustwo.ini (the in-game menu's Game tab turns them on and off as you play).
CHEATS = (('cheat_no_damage', 'No damage', "Godzilla's health is full again the moment he is hit."),
          ('cheat_infinite_breath', 'Infinite atomic breath',
           'The temperature is at its maximum again right after each atomic breath.'),
          ('cheat_all_kaiju', 'Unlock all kaiju',
           'Every kaiju is unlocked to play. The game saves them as unlocked: they stay unlocked when this '
           'is turned off.'))
MODS, MODS_CONFIG, MOD_PRESETS = DATA / 'mods', DATA / 'mods.json', DATA / 'mods_presets.json'
PATCHES, PATCHES_CONFIG = DATA / 'patches', DATA / 'patches.json'


def load_settings():
    try:
        values = json.loads(SETTINGS.read_text(encoding='utf-8-sig'))  # a BOM from Notepad or PowerShell is fine
    except (OSError, ValueError):
        values = {}
    return {**DEFAULTS, **{k: v for k, v in values.items() if k in DEFAULTS}}


def save_settings(values):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(values, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def read_ini():
    from graphics_options import read_ini as read
    return read(INI)


def write_ini(updates):
    from graphics_options import write_keys
    write_keys(INI, updates)


def game_problem(folder):
    """Why a folder is not a usable GODZILLA dump, or None when it is."""
    if not folder:
        return 'No game folder chosen yet.'
    folder = Path(folder)
    if not (folder / 'eboot.bin').is_file():
        return 'This folder has no eboot.bin: choose the folder of your dump (with eboot.bin, sce_module, sce_sys).'
    if not (folder / 'sce_module' / 'libc.prx').is_file():
        return 'sce_module/libc.prx is missing: the dump is incomplete.'
    from prepare import read_sfo
    sfo = read_sfo(folder / 'sce_sys' / 'param.sfo') or {}
    if sfo.get('TITLE_ID') not in TITLE_IDS and 'GODZILLA' not in str(sfo.get('TITLE', '')).upper():
        return f'This is {sfo.get("TITLE", "another game")} ({sfo.get("TITLE_ID", "?")}), not GODZILLA.'
    # The 01.01 update alone has eboot.bin, sce_module, sce_sys and the menus but none of the stages:
    # the game then runs until a stage loads and crashes there (issue #10).
    missing = [name for name in BASE_GAME_FILES if not (folder / name).is_file()]
    if missing:
        return (f'{missing[0]} and other files of the base game are missing: this folder holds only part of '
                'the game (the 01.01 update on its own has no stages). Choose a dump of the base game with the '
                'update copied over it.')
    return None


def game_sfo(folder):
    """The values of the game folder's param.sfo ({} when there is none)."""
    from prepare import read_sfo
    return (read_sfo(Path(folder) / 'sce_sys' / 'param.sfo') or {}) if folder else {}


def game_version(folder):
    sfo = game_sfo(folder)
    return game_release.describe(sfo.get('TITLE_ID'), sfo.get('APP_VER'))


def game_title_id(folder):
    return game_sfo(folder).get('TITLE_ID')


# The game's version with its update. Online, copies only meet copies of the same version (the match key in
# src/runtime_np.c): 01.01 changed the game's code and data and added a kaiju a 01.00 copy cannot load.
LATEST_GAME_VERSION = '01.01'


def online_version_note(folder, environ=os.environ):
    """What the Online page says about the game's version (MT_PATCH_DIR's update when one is set)."""
    version = title_id = None
    for candidate in (environ.get('MT_PATCH_DIR'), folder):
        if candidate and not version:
            sfo = game_sfo(candidate)
            version, title_id = sfo.get('APP_VER'), sfo.get('TITLE_ID')
    if not version:
        return ''
    # Each release has its own players (src/runtime_np.c match_key): the European game's stages and code
    # differ from the US one's.
    if title_id and title_id != game_release.DEFAULT_TITLE_ID:
        return (f'Your game is {game_release.release_name(title_id)}, version {version}: you meet the players who '
                'have the same release and version. Copies of the US release are not matched with it, as their '
                'games differ.')
    if version == LATEST_GAME_VERSION:
        return f'Your game is version {version}: you meet the players who have the same version.'
    return (f'Your game is version {version}, without the {LATEST_GAME_VERSION} update: you only meet players who '
            f'also have {version}. Most players have {LATEST_GAME_VERSION} (it adds Godzilla 1964), and copies of '
            'different versions cannot play each other.')


def game_environment(values):
    """The variables run.py and the game read, from the launcher's settings."""
    # The chosen language, or its nearest in the game's release (English when the release does not have it).
    language = game_release.language_for(game_title_id(values['game_dir']), values['language'])
    env = {**os.environ, 'MT_GAME_DIR': values['game_dir'], 'MT_LANGUAGE': language,
           'MT_UNLOCK_ADDONS': '1' if values['unlock_addons'] else '0', 'MT_CONFIG': str(INI),
           'MT_DATA_DIR': str(DATA), 'MT_MODS_ENABLED': '1' if values.get('mods_enabled', True) else '0',
           'MT_PORT_VERSION': VERSION, 'PYTHONIOENCODING': 'utf-8'}
    # The startup options are built-in patches (run.py adds them to the ones MT_PATCHES already names).
    chosen = [n for n in os.environ.get('MT_PATCHES', '').split(';') if n.strip()]
    chosen += [patch for key, patch, _, _ in STARTUP_PATCHES if values.get(key) and patch not in chosen]
    if chosen:
        env['MT_PATCHES'] = ';'.join(chosen)
    # Online play through a shadNet server (src/runtime_shadnet.c): VS Mode signs in when it opens.
    if values.get('online_server', '').strip() and values.get('online_user', '').strip():
        env['MT_SHADNET_SERVER'] = values['online_server'].strip()
        env['MT_SHADNET_USER'] = values['online_user'].strip()
        env['MT_SHADNET_PASSWORD'] = values.get('online_password', '')
        if values.get('online_email', '').strip():
            env['MT_SHADNET_EMAIL'] = values['online_email'].strip()
        if values.get('online_group', '').strip():
            env['MT_SHADNET_GROUP'] = values['online_group'].strip()
        if values.get('online_secret', '').strip():
            env['MT_SHADNET_SECRET'] = values['online_secret'].strip()
    changed = {k: v for k, v in values['keys'].items() if v and v != dict((a, d) for a, _, d in KEYS).get(k)}
    if changed:
        # ',' and '=' separate the entries: the runtime knows those two keys as Comma and Equals.
        env['MT_KEY_MAP'] = ','.join(f'{k}={v.replace(",", "Comma").replace("=", "Equals")}' for k, v in changed.items())
    return env


# An invite to a shadNet server, one line for a chat message: "minustwo:host[:port]/registration key" (without
# "/key" for a server anyone may join). The Online page reads it into the server address and registration key.
INVITE_PREFIX = 'minustwo:'


def invite_code(server, secret=''):
    """The invite code for a server address and its registration key; '' without an address."""
    server, secret = server.strip(), secret.strip()
    if not server:
        return ''
    return f'{INVITE_PREFIX}{server}/{secret}' if secret else f'{INVITE_PREFIX}{server}'


def parse_invite(text):
    """(server address, registration key) from an invite code, or None when `text` is not one. What chat apps
    put around a pasted line is ignored: spaces, quotes, `code` marks, <angle brackets>, and minustwo:// for
    minustwo:."""
    code = text.strip().strip('`\'"<> \t\r\n')
    if not code[:len(INVITE_PREFIX)].lower() == INVITE_PREFIX:
        return None
    rest = code[len(INVITE_PREFIX):]
    server, _, secret = (rest[2:] if rest.startswith('//') else rest).partition('/')
    if not re.fullmatch(r'[A-Za-z0-9.\-]+(:\d{1,5})?', server) or any(c.isspace() for c in secret):
        return None
    return server, secret


def load_json(path, default):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def write_json(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def host_environment():
    """The session's environment for programs outside the AppImage (file manager, browser): without the
    bundle's library and Python paths, which would break them."""
    env = dict(os.environ)
    for name in ('LD_LIBRARY_PATH', 'PYTHONHOME', 'PYTHONPATH', 'TCL_LIBRARY', 'TK_LIBRARY'):
        env.pop(name, None)
    return env


def open_path(target):
    """A folder, file or web page in the desktop's own program (Explorer, Finder, the file manager, the browser)."""
    if sys.platform == 'win32':
        os.startfile(target)
    else:
        subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(target)], env=host_environment(),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def game_command():
    return [sys.executable, '--run'] if FROZEN else [sys.executable, str(PORT / 'run.py')]


def session_line(environ=os.environ, now=None):
    """The game log's first line: this build, its package, how and when the game was started."""
    package = ('from source' if not FROZEN else 'Windows zip' if sys.platform == 'win32' else
               'macOS app' if sys.platform == 'darwin' else
               'Linux AppImage' if environ.get('APPIMAGE') else 'Linux')
    steam = any(environ.get(name) for name in ('SteamGameId', 'SteamClientLaunch'))
    started = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))
    return f'Minus Two {VERSION} ({package}{", started through Steam" if steam else ""}), {started}\n'


def start_game(values, log_file, lines=()):
    """run.py with the launcher's settings, its output into log_file after the session line and `lines` (what
    the launcher's save sync did since the last start)."""
    log_file.write(session_line().encode())
    for line in lines:
        log_file.write(f'{line}\n'.encode('utf-8', 'replace'))
    log_file.flush()
    no_window = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    return subprocess.Popen(game_command(), cwd=PORT, env=game_environment(values), stdin=subprocess.DEVNULL,
                            stdout=log_file, stderr=subprocess.STDOUT, creationflags=no_window)


def sync_game(values):
    """(title id, version) of the game run.py starts (with MT_PATCH_DIR's update when one is set), for the save
    sync's version check and its uploads' note."""
    sfo = game_sfo(os.environ.get('MT_PATCH_DIR')) or game_sfo(values['game_dir'])
    return sfo.get('TITLE_ID'), sfo.get('APP_VER')


def game_option(args):
    """The folder after --game in the command line, or None when the option is not given."""
    if '--game' not in args:
        return None
    index = args.index('--game') + 1
    return args[index] if index < len(args) else None


def prepare_without_window(game_dir=None):
    """The game image steps only (run.py --prepare), for a launcher's setup screen: its progress lines go to
    this process's output."""
    values = load_settings()
    if game_dir:
        values['game_dir'] = game_dir
    problem = game_problem(values['game_dir'])
    if problem:
        print(problem, file=sys.stderr)
        return 1
    no_window = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    return subprocess.run([*game_command(), '--prepare'], cwd=PORT, env=game_environment(values),
                          stdin=subprocess.DEVNULL, creationflags=no_window).returncode


def play_without_window(game_dir=None):
    values = load_settings()
    # --game is for this start only: settings.json keeps the player's own choice.
    if game_dir:
        values['game_dir'] = game_dir
    problem = game_problem(values['game_dir'])
    if problem:
        print(problem, file=sys.stderr)
        return 1
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, 'wb') as log:
        return start_game(values, log).wait()


PAGES = (('play', 'Play'), ('graphics', 'Graphics'), ('display', 'Display & FPS'), ('game', 'Game'),
         ('online', 'Online'), ('controls', 'Controls'), ('mods', 'Mods & patches'), ('achievements', 'Achievements'),
         ('advanced', 'Advanced'))
ANISOTROPY = (('Game default', '0'), ('2x', '2'), ('4x', '4'), ('8x', '8'), ('16x', '16'))
# GODZILLA's look: near black, the atomic blue of its menus and HUD, the red of the ゴジラ in its logo.
BG, PANEL, CARD, LINE = '#06080c', '#0b0f15', '#121a24', '#1d2836'
TEXT, MUTED, ACCENT, ACCENT_HI, RED = '#e6edf5', '#7f8da0', '#1680d8', '#4cb4ff', '#d3202a'
WARN = '#f0a640'  # a file two mods change
GRADE_COLOURS = {'Platinum': '#a9d8f5', 'Gold': '#e2b44c', 'Silver': '#c3cad3', 'Bronze': '#c98552'}


def display_refresh():
    """(width, height, refresh rate) of the primary display's current mode, or None (Windows only)."""
    if sys.platform != 'win32':
        return None
    import ctypes
    from ctypes import wintypes

    class DEVMODEW(ctypes.Structure):
        _fields_ = [('dmDeviceName', wintypes.WCHAR * 32), ('dmSpecVersion', wintypes.WORD),
                    ('dmDriverVersion', wintypes.WORD), ('dmSize', wintypes.WORD), ('dmDriverExtra', wintypes.WORD),
                    ('dmFields', wintypes.DWORD), ('dmPosition', wintypes.LONG * 2), ('dmOrientation', wintypes.DWORD),
                    ('dmFixedOutput', wintypes.DWORD), ('dmColor', ctypes.c_short), ('dmDuplex', ctypes.c_short),
                    ('dmYResolution', ctypes.c_short), ('dmTTOption', ctypes.c_short), ('dmCollate', ctypes.c_short),
                    ('dmFormName', wintypes.WCHAR * 32), ('dmLogPixels', wintypes.WORD), ('dmBitsPerPel', wintypes.DWORD),
                    ('dmPelsWidth', wintypes.DWORD), ('dmPelsHeight', wintypes.DWORD), ('dmDisplayFlags', wintypes.DWORD),
                    ('dmDisplayFrequency', wintypes.DWORD)]
    mode = DEVMODEW()
    mode.dmSize = ctypes.sizeof(DEVMODEW)
    try:
        if ctypes.windll.user32.EnumDisplaySettingsW(None, -1, ctypes.byref(mode)):
            return mode.dmPelsWidth, mode.dmPelsHeight, mode.dmDisplayFrequency
    except (AttributeError, OSError):
        pass
    return None


def graphics_card():
    """The graphics card the game will use, from the port's Vulkan check (bin/minustwo-gpu-capabilities):
    its name, '' when the check found none, None when the check could not run."""
    name = 'minustwo-gpu-capabilities' + ('.exe' if sys.platform == 'win32' else '')
    tool = PORT / 'bin' / name
    if not tool.is_file():
        tool = PORT / 'out' / name
    try:
        done = subprocess.run([str(tool)], capture_output=True, text=True, timeout=10,
                              creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    for line in (done.stdout + done.stderr).splitlines():  # it reports on stderr
        if line.startswith('GPU scene scaling: '):
            name = line[len('GPU scene scaling: '):]
            for tail in (' supports', ' does not', ' cannot'):
                name = name.split(tail)[0]
            return name.strip()
    return ''


# ---- updates (GitHub releases) ------------------------------------------------------------------
def version_tuple(text):
    return tuple(int(number) for number in re.findall(r'\d+', text or ''))


def release_info(release, repo, suffix=PACKAGE_SUFFIX):
    """(version, package URL, checksum URL, page URL) of a GitHub release (the API's JSON): this system's
    package (`suffix`: the Windows zip, the macOS zip, the AppImage) and the `<package>.sha256` published
    beside it (None when missing)."""
    assets = {a.get('name', ''): a.get('browser_download_url') for a in release.get('assets', [])}
    package = next((name for name in assets if name.lower().endswith(suffix)), None)
    return ('.'.join(re.findall(r'\d+', release.get('tag_name', ''))), assets.get(package),
            assets.get(f'{package}.sha256') if package else None,
            release.get('html_url') or f'https://github.com/{repo}/releases/latest')


# The systems' own bundles of CA certificates: Debian, Ubuntu, Arch and SteamOS; Fedora; openSUSE; macOS.
CA_BUNDLES = ('/etc/ssl/certs/ca-certificates.crt', '/etc/pki/tls/certs/ca-bundle.crt', '/etc/ssl/ca-bundle.pem',
              '/etc/ssl/cert.pem')


def https_context():
    """TLS for GitHub. A frozen launcher's OpenSSL looks for CA certificates where the system it was built
    on keeps them: the AppImage's (built on Ubuntu) in /usr/lib/ssl, which SteamOS does not have, so every
    request failed there (no update box, "Could not check for updates"). Where that place is missing, the
    system's own bundle is used."""
    import ssl
    context = ssl.create_default_context()
    paths = ssl.get_default_verify_paths()
    if sys.platform != 'win32' and not paths.cafile and not paths.capath:
        bundle = next((path for path in CA_BUNDLES if os.path.isfile(path)), None)
        if bundle:
            context.load_verify_locations(cafile=bundle)
    return context


def latest_release(repo=None):
    """The newest release of `repo` (GitHub's API; MT_UPDATE_FEED: another URL of the same JSON, to try an
    update without publishing one)."""
    import urllib.request
    repo = repo or GITHUB_REPO
    feed = os.environ.get('MT_UPDATE_FEED') or f'https://api.github.com/repos/{repo}/releases/latest'
    request = urllib.request.Request(feed,
                                     headers={'Accept': 'application/vnd.github+json',
                                              'User-Agent': 'minustwo-launcher'})
    with urllib.request.urlopen(request, timeout=15, context=https_context()) as response:
        return release_info(json.load(response), repo)


def fetch_checked(url, checksum_url, path, progress=lambda percent: None):
    """Downloads `url` to `path` and checks it against the SHA-256 published at `checksum_url`; a
    download that does not match is removed. Raises OSError."""
    import hashlib
    import urllib.request
    if not checksum_url:
        raise OSError('the release has no checksum (.sha256) beside its zip')
    request = urllib.request.Request(checksum_url, headers={'User-Agent': 'minustwo-launcher'})
    context = https_context()
    with urllib.request.urlopen(request, timeout=30, context=context) as response:
        words = response.read(4096).decode('ascii', 'replace').split()
    if not words or not re.fullmatch(r'[0-9a-fA-F]{64}', words[0]):
        raise OSError('the release checksum is not a SHA-256')
    path, digest = Path(path), hashlib.sha256()
    request = urllib.request.Request(url, headers={'User-Agent': 'minustwo-launcher'})
    with urllib.request.urlopen(request, timeout=60, context=context) as response, open(path, 'wb') as out:
        total, done, shown = int(response.headers.get('Content-Length') or 0), 0, -1
        while chunk := response.read(1 << 20):
            out.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            percent = done * 100 // total if total else 0
            if percent != shown:
                shown = percent
                progress(percent)
    if digest.hexdigest() != words[0].lower():
        path.unlink()
        raise OSError('the download does not match the published checksum')


def download_update(url, checksum_url, folder, progress=lambda percent: None, launcher='MinusTwo.exe'):
    """Windows and macOS: downloads the release zip into `folder`, checks it against the published SHA-256
    and unpacks it; returns the unpacked folder that holds `launcher` (MinusTwo.exe, or MinusTwo.app on
    macOS). Raises OSError when anything is wrong."""
    import shutil
    import zipfile
    folder = Path(folder)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    archive = folder / 'update.zip'
    fetch_checked(url, checksum_url, archive, progress)
    if sys.platform == 'darwin':
        # ditto keeps what an app bundle needs and zipfile loses: symbolic links and executable bits.
        unpacked = subprocess.run(['ditto', '-x', '-k', str(archive), str(folder / 'new')], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True)
        if unpacked.returncode:
            raise OSError(f'the download is not a zip: {unpacked.stdout.strip()}')
    else:
        try:
            with zipfile.ZipFile(archive) as package:
                package.extractall(folder / 'new')
        except zipfile.BadZipFile as error:
            raise OSError(f'the download is not a zip: {error}') from error
    archive.unlink()
    new = next((found.parent for found in (folder / 'new').rglob(launcher)), None)
    if not new:
        raise OSError(f'{launcher} is missing from the download')
    return new


def replace_appimage(url, checksum_url, target, progress=lambda percent: None):
    """Linux: the AppImage at `target` replaced by the release's once it matches its checksum. The swap is
    a rename, so the running copy keeps its own file until it exits; nothing changes when it fails."""
    target = Path(os.path.realpath(target))  # through a symlink, the file behind it is the one to replace
    partial = target.with_name(target.name + '.update')
    try:
        fetch_checked(url, checksum_url, partial, progress)
        partial.chmod(partial.stat().st_mode | 0o755)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def relaunch_appimage(target):
    """Starts the new AppImage apart from this one: the old mount's variables must not leak into it."""
    env = host_environment()
    for name in ('APPIMAGE', 'APPDIR', 'ARGV0', 'OWD'):
        env.pop(name, None)
    subprocess.Popen([str(target)], cwd=str(Path(target).parent), env=env, stdin=subprocess.DEVNULL,
                     start_new_session=True)


def copy_over(source, target):
    """The new version's files over an installation, never the player's (USER_FILES)."""
    import shutil
    shutil.copytree(source, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*USER_FILES))


def installation():
    """The folder an update replaces: the one with MinusTwo.exe, or on macOS the one with MinusTwo.app (whose
    Contents/Resources is PORT)."""
    bundle = PORT.parent.parent
    if sys.platform == 'darwin' and PORT.name == 'Resources' and bundle.suffix == '.app':
        return bundle.parent
    return PORT


def replace_apps(source, target):
    """macOS: the new apps in `source` in place of those in `target` (MAC_APPS; Play MinusTwo.app only where
    the player has it). Each is copied beside the old one, then swapped in by renames: a copy that fails
    leaves the old app. The player's files are in Application Support, never in the apps."""
    import shutil
    for name in MAC_APPS:
        new, old = Path(source) / name, Path(target) / name
        if not new.is_dir() or (name != MAC_APPS[0] and not old.exists()):
            continue
        staged, retired = old.with_name(f'{name}.update'), old.with_name(f'{name}.old')
        for leftover in (staged, retired):
            shutil.rmtree(leftover, ignore_errors=True)
        try:
            shutil.copytree(new, staged, symlinks=True)
        except OSError:
            shutil.rmtree(staged, ignore_errors=True)
            raise
        if old.exists():
            os.rename(old, retired)
        os.rename(staged, old)
        shutil.rmtree(retired, ignore_errors=True)


def launcher_in(folder):
    """The launcher executable of an installation (or of an unpacked update)."""
    folder = Path(folder)
    if sys.platform == 'darwin':
        return folder / 'MinusTwo.app' / 'Contents' / 'MacOS' / 'MinusTwo'
    return folder / 'MinusTwo.exe'


def wait_for_exit(pid, seconds=60):
    if sys.platform == 'win32':
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if handle:
            kernel.WaitForSingleObject(handle, seconds * 1000)
            kernel.CloseHandle(handle)
        return
    for _tick in range(seconds * 10):
        try:
            os.kill(pid, 0)
        except OSError:  # gone (or never ours)
            return
        time.sleep(0.1)


def alert(text):
    """A message for the player where no launcher window is open (the installer has none)."""
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, 'Minus Two', 0x10)
    elif sys.platform == 'darwin':
        subprocess.run(['osascript', '-e', f'display alert "Minus Two" message {json.dumps(text)}'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(text, file=sys.stderr)


def install_update(target, wait_pid):
    """--install-update TARGET PID, run by the downloaded version from its temporary folder: waits for
    the old launcher to close, puts this version over TARGET (its installation folder) and starts it
    there, which opens on the page the old one showed (RESUME)."""
    target = Path(target)
    wait_for_exit(int(wait_pid))
    for _attempt in range(30):
        try:
            if sys.platform == 'darwin':
                replace_apps(installation(), target)
            else:
                copy_over(PORT, target)
            break
        except OSError:  # a file still in use: the old launcher is closing
            time.sleep(1)
    else:
        alert('Could not install the update (files in use). Close the game and the launcher, then try again.')
        return 1
    subprocess.Popen([str(launcher_in(target))], cwd=str(target), stdin=subprocess.DEVNULL,
                     start_new_session=sys.platform != 'win32')
    return 0


def save_resume(page, geometry):
    """Before an update's restart: the page and the window (Tk geometry) to open again, and this version."""
    try:
        RESUME.write_text(json.dumps({'page': page, 'geometry': geometry, 'version': VERSION, 'time': time.time()}))
    except OSError:
        pass


def take_resume():
    """What save_resume left, once; None when there is none or it is from more than ten minutes ago (an
    update that never restarted)."""
    try:
        state = json.loads(RESUME.read_text())
    except (OSError, ValueError):
        return None
    finally:
        RESUME.unlink(missing_ok=True)
    try:
        recent = 0 <= time.time() - float(state['time']) < 600
    except (TypeError, KeyError, ValueError):
        return None
    return state if recent else None


class Launcher:
    """The window: GODZILLA's pages in a sidebar (as the God of War III and Bloodborne ports have
    them), the Play page with the game's key art, a ready check and quick settings, and the PLAY bar."""

    def __init__(self):
        import tkinter as tk
        from tkinter import ttk
        import tkinter.font as tkfont
        self.tk, self.ttk = tk, ttk
        self.values = load_settings()
        self.ini = read_ini()
        self.process = None
        self.root = tk.Tk()
        self.root.withdraw()
        if sys.platform == 'darwin':
            # macOS Tk counts 72 pixels per inch: 96 makes the sizes below (96-DPI pixels and
            # points) come out as on Windows; the system scales them for Retina displays.
            self.root.tk.call('tk', 'scaling', 96 / 72)
        self.root.title('GODZILLA — Minus Two')
        self.root.configure(bg=BG)
        families = set(tkfont.families(self.root))
        # Windows' fonts, else ones macOS (Impact too, Helvetica Neue, Avenir, Hiragino) and Linux and the
        # Steam Deck (Noto, DejaVu) have.
        self.ui_face = next((n for n in ('Segoe UI', 'Helvetica Neue') if n in families), 'Segoe UI')
        self.ui_bold_face = next((n for n in ('Segoe UI Semibold', 'Helvetica Neue') if n in families), self.ui_face)
        pick = lambda *names: next((n for n in names if n in families), self.ui_face)  # noqa: E731
        self.title_face = pick('Impact', 'Bahnschrift SemiBold Condensed', 'Segoe UI Black', 'Noto Sans Display',
                               'DejaVu Sans')
        self.nav_face = pick('Bahnschrift SemiBold', 'Segoe UI Semibold', 'Avenir Next Condensed', 'Noto Sans',
                             'DejaVu Sans')
        self.kana_face = pick('Yu Gothic UI Semibold', 'Yu Gothic UI', 'Meiryo', 'Hiragino Sans', 'Noto Sans CJK JP',
                              'Noto Sans JP', 'Segoe UI')
        self.has_kana = self.kana_face in families  # without a Japanese font, ゴジラ would be boxes
        # Sizes in 96-DPI pixels, scaled to the display (the process is DPI-aware: crisp text).
        self.scale = self.root.winfo_fpixels('1i') / 96.0
        width, height = int(1120 * self.scale), int(760 * self.scale)
        width = min(width, int(self.root.winfo_screenwidth() * 0.9))
        height = min(height, int(self.root.winfo_screenheight() * 0.9))
        self.root.geometry(f'{width}x{height}+{(self.root.winfo_screenwidth() - width) // 2}'
                           f'+{(self.root.winfo_screenheight() - height) // 2}')
        self.root.minsize(min(self.px(960), width), min(self.px(640), height))
        try:
            self.root.iconphoto(True, tk.PhotoImage(file=str(PORT / 'launcher' / 'minustwo.png')))
        except tk.TclError:
            pass
        self.style()
        self.art = None          # the key art (PIL image) of the chosen dump
        self.banner_photo = None
        # Save sync (scripts/save_sync.py), on when user/save_server.json exists: the Play page shows it.
        import save_sync
        self.sync_lines = []     # its log lines since the last start, for the game log
        self.sync_thread = None  # its check or answer running now
        self.play_wait = None    # PLAY waits (until this time) for that to end
        self.sync = save_sync.for_port(os.environ, DATA, log=self.sync_log, port_version=VERSION,
                                       game=sync_game(self.values))
        self.build()
        self.refresh_game()
        self.resume(take_resume())
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.deiconify()
        self.dark_title_bar()
        # The card check runs on a thread; the window picks its answer up (Tk is not called from threads).
        import queue
        self.card_answer = queue.Queue()
        threading.Thread(target=lambda: self.card_answer.put(graphics_card()), daemon=True).start()
        self.root.after(100, self.poll_card)
        # Answers of the update check and download, run on the window's thread.
        self.ui_calls = queue.Queue()
        self.root.after(150, self.poll_ui)
        if self.sync.on:
            self.sync_job(self.sync.check)
            self.root.after(500, self.poll_sync)
        self.update_box = None
        self.pending_update = None  # an update ready while the game runs: installed once it closes
        if GITHUB_REPO and self.values.get('check_updates', True):
            threading.Thread(target=self.check_update, daemon=True).start()

    def px(self, value):
        return int(round(value * self.scale))

    def fitted(self, face, size, text, width):
        """(face, size): at most `size`, smaller until `text` fits in `width` pixels. Impact fits; the
        fonts Linux has instead are wider."""
        import tkinter.font as tkfont
        while size > 8 and tkfont.Font(root=self.root, family=face, size=size).measure(text) > width:
            size -= 1
        return (face, size)

    def font(self, size, weight='normal', face=None):
        face = face or self.ui_face
        return (face, size, weight) if weight != 'normal' else (face, size)

    def dark_title_bar(self):
        """Windows 11: a title bar in the window's own black instead of the light default."""
        if sys.platform != 'win32':
            return
        try:
            import ctypes
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            on, caption = ctypes.c_int(1), ctypes.c_int(int(BG[5:7] + BG[3:5] + BG[1:3], 16))  # COLORREF: 0x00BBGGRR
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4)        # immersive dark mode
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), 4)   # caption colour
        except (AttributeError, OSError):
            pass

    def check_images(self):
        """Check box images, 18 px scaled: a dark box, and the accent with a tick when set."""
        n = self.px(18)
        images = []
        for checked in (False, True):
            image = self.tk.PhotoImage(width=n + self.px(10), height=n)
            image.put(ACCENT_HI if checked else '#3a4a5c', to=(0, 0, n, n))
            border = max(1, self.px(1))
            image.put(ACCENT if checked else CARD, to=(border, border, n - border, n - border))
            if checked:  # a tick from (0.22n, 0.52n) down to (0.42n, 0.72n), up to (0.78n, 0.28n)
                width = max(2, round(n / 8))
                x0, y0, x1, y1, x2, y2 = .22 * n, .52 * n, .42 * n, .72 * n, .78 * n, .28 * n
                for t in range(60):
                    f = t / 59
                    for x, y in ((x0 + (x1 - x0) * f, y0 + (y1 - y0) * f), (x1 + (x2 - x1) * f, y1 + (y2 - y1) * f)):
                        image.put('#f2f8ff', to=(int(x), int(y), int(x) + width, int(y) + width))
            images.append(image)
        self.check_off, self.check_on = images

    def style(self):
        s = self.ttk.Style(self.root)
        s.theme_use('clam')
        self.check_images()
        s.element_create('Mt.indicator', 'image', self.check_off, ('selected', self.check_on), sticky='')
        s.layout('TCheckbutton', [('Checkbutton.padding', {'sticky': 'nswe', 'children': [
            ('Mt.indicator', {'side': 'left', 'sticky': ''}),
            ('Checkbutton.focus', {'side': 'left', 'sticky': 'w', 'children': [
                ('Checkbutton.label', {'sticky': 'nswe'})]})]})])
        base = self.font(10)
        s.configure('.', background=PANEL, foreground=TEXT, fieldbackground=CARD, bordercolor=LINE, lightcolor=LINE,
                    darkcolor=LINE, troughcolor=CARD, focuscolor=ACCENT, font=base)
        s.configure('TFrame', background=PANEL)
        s.configure('TLabel', background=PANEL, foreground=TEXT)
        s.configure('Muted.TLabel', foreground=MUTED, font=self.font(9))
        s.configure('Section.TLabel', foreground=ACCENT_HI, font=(self.title_face, 15))
        s.configure('Heading.TLabel', font=(self.title_face, 24))
        s.configure('Version.TLabel', foreground=ACCENT_HI, font=self.font(12, 'bold', self.ui_bold_face))
        s.configure('Check.TLabel', font=self.font(11))
        s.configure('TButton', background=CARD, foreground=TEXT, padding=self.px(6), borderwidth=self.px(1))
        s.map('TButton', background=[('active', LINE), ('disabled', PANEL)], foreground=[('disabled', MUTED)])
        s.configure('Play.TButton', background=ACCENT, foreground='#f2f8ff', font=(self.title_face, 20),
                    padding=(self.px(46), self.px(4)), borderwidth=0)
        s.map('Play.TButton', background=[('active', ACCENT_HI), ('disabled', '#1a2a3a')],
              foreground=[('disabled', MUTED)])
        s.configure('TCheckbutton', background=PANEL, foreground=TEXT, padding=(0, self.px(3)))
        s.map('TCheckbutton', background=[('active', PANEL)])
        s.configure('TCombobox', arrowcolor=MUTED, foreground=TEXT, padding=self.px(4), arrowsize=self.px(14))
        s.map('TCombobox', fieldbackground=[('readonly', CARD)], foreground=[('readonly', TEXT)],
              selectbackground=[('readonly', CARD)], selectforeground=[('readonly', TEXT)])
        for option, value in (('background', CARD), ('foreground', TEXT), ('selectBackground', ACCENT),
                              ('selectForeground', '#f2f8ff'), ('font', base)):
            self.root.option_add(f'*TCombobox*Listbox.{option}', value)
        s.configure('TEntry', fieldbackground=CARD, foreground=TEXT, insertcolor=TEXT, padding=self.px(4))
        s.configure('Trophy.Horizontal.TProgressbar', background=ACCENT, troughcolor=CARD, bordercolor=LINE,
                    lightcolor=ACCENT_HI, darkcolor=ACCENT, thickness=self.px(10))
        s.configure('Vertical.TScrollbar', background='#26364a', troughcolor=PANEL, bordercolor=PANEL, arrowcolor=MUTED,
                    lightcolor='#26364a', darkcolor='#26364a', arrowsize=self.px(14))
        s.map('Vertical.TScrollbar', background=[('active', '#33475f')])
        s.configure('Horizontal.TScale', background=ACCENT, troughcolor=CARD, bordercolor=LINE, lightcolor=ACCENT_HI,
                    darkcolor=ACCENT, sliderlength=self.px(14), gripcount=0)
        s.map('Horizontal.TScale', background=[('active', ACCENT_HI)])

    # ---- layout -------------------------------------------------------------------------------
    def build(self):
        tk = self.tk
        side = tk.Frame(self.root, bg=BG, width=self.px(236))
        side.pack(side='left', fill='y')
        side.pack_propagate(False)
        brand = tk.Frame(side, bg=BG)
        brand.pack(anchor='w', padx=self.px(24), pady=(self.px(22), self.px(20)))
        if self.has_kana:
            tk.Label(brand, text='ゴジラ', bg=BG, fg=RED, font=(self.kana_face, 11, 'bold')).pack(anchor='w')
        tk.Label(brand, text='GODZILLA', bg=BG, fg=TEXT,
                 font=self.fitted(self.title_face, 31, 'GODZILLA', self.px(236 - 2 * 24))).pack(anchor='w')
        tk.Label(brand, text=f'Minus Two {VERSION} · native PC port', bg=BG, fg=MUTED, font=self.font(9),
                 wraplength=self.px(236 - 2 * 24), justify='left').pack(anchor='w')
        self.nav, self.current = {}, None
        for name, title in PAGES:
            row = tk.Frame(side, bg=BG, cursor='hand2')
            row.pack(fill='x')
            bar = tk.Frame(row, bg=BG, width=self.px(4))
            bar.pack(side='left', fill='y')
            label = tk.Label(row, text=title, bg=BG, fg=TEXT, anchor='w', font=(self.nav_face, 13),
                             padx=self.px(20), pady=self.px(9))
            label.pack(side='left', fill='x', expand=True)
            for widget in (row, label):
                widget.bind('<Button-1>', lambda _e, n=name: self.show(n))
                widget.bind('<Enter>', lambda _e, n=name: self.hover(n, True))
                widget.bind('<Leave>', lambda _e, n=name: self.hover(n, False))
            self.nav[name] = (row, bar, label)
        tk.Frame(side, bg=BG).pack(fill='both', expand=True)
        self.side = side
        menu_key = 'Command-comma' if sys.platform == 'darwin' else 'Insert'
        self.side_note = tk.Label(side, text=f'In the game: {menu_key} or R3+L2\nopens the port\'s menu.', bg=BG,
                                  fg=MUTED, font=self.font(9), justify='left')
        self.side_note.pack(anchor='w', padx=self.px(24), pady=(0, self.px(18)))

        right = tk.Frame(self.root, bg=PANEL)
        right.pack(side='left', fill='both', expand=True)
        bar = tk.Frame(right, bg=BG, height=self.px(76))
        bar.pack(fill='x', side='bottom')
        bar.pack_propagate(False)
        self.summary = tk.Label(bar, text='', bg=BG, fg=MUTED, font=self.font(10), anchor='w')
        self.summary.pack(side='left', padx=self.px(26))
        self.play_button = self.ttk.Button(bar, text='PLAY', style='Play.TButton', command=self.play)
        self.play_button.pack(side='right', padx=(self.px(10), self.px(26)), pady=self.px(12))
        self.ttk.Button(bar, text='Save', command=self.save).pack(side='right', pady=self.px(12))
        self.content = tk.Frame(right, bg=PANEL)
        self.content.pack(fill='both', expand=True)

        self.pages = {}
        self.scrollers = {}  # page name -> the canvas the wheel scrolls
        self.build_play()
        self.build_graphics()
        self.build_display()
        self.build_game()
        self.build_online()
        self.build_controls()
        self.build_mods()
        self.build_achievements()
        self.build_advanced()
        self.root.bind_all('<MouseWheel>', self.wheel)
        if self.root.tk.call('tk', 'windowingsystem') == 'x11':
            # Tk 8.6 on Linux (the AppImage, the Steam Deck) reports the wheel as buttons 4 and 5.
            self.root.bind_all('<Button-4>', self.wheel)
            self.root.bind_all('<Button-5>', self.wheel)
        # The wheel scrolls the page, not the choice of the drop-down box under the pointer.
        for sequence in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
            self.root.unbind_class('TCombobox', sequence)
        for var in (self.mode_var, self.resolution_var, self.vsync_var, self.match_refresh_var, self.fps_var):
            var.trace_add('write', lambda *_a: self.update_summary())
        self.update_summary()
        self.show('play')

    def resume(self, state):
        """After an update's restart: the page and the window the previous version had (take_resume)."""
        if not state:
            return
        geometry = str(state.get('geometry', ''))
        if re.fullmatch(r'\d+x\d+[+-]-?\d+[+-]-?\d+', geometry):
            self.root.geometry(geometry)
        if state.get('page') in self.pages:
            self.show(state['page'])
        if state.get('version') != VERSION:
            self.summary.configure(text=f'Updated to version {VERSION}.', fg=ACCENT_HI)
            self.root.after(8000, self.update_summary)
        self.root.lift()
        self.root.focus_force()

    def hover(self, name, inside):
        if name != self.current:
            row, bar, label = self.nav[name]
            for widget in (row, label):
                widget.configure(bg='#0f141c' if inside else BG)

    def show(self, name):
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill='both', expand=True)
        self.current = name
        for n, (row, bar, label) in self.nav.items():
            active = n == name
            row.configure(bg=PANEL if active else BG)
            label.configure(bg=PANEL if active else BG, fg=ACCENT_HI if active else TEXT)
            bar.configure(bg=ACCENT_HI if active else BG)
        if name == 'achievements':
            self.refresh_achievements()  # the game may have unlocked some since
        if name == 'mods':
            self.refresh_mods()  # mods may have been added to the folder since

    def scrolling(self, name, padding=0):
        """Page `name`, which scrolls when the window is shorter than it (the Steam Deck's 800 pixels):
        returns the frame to fill. The scrollbar shows only then, and the page scrolls a little past its
        last row; the wheel scrolls it (wheel())."""
        tk, ttk = self.tk, self.ttk
        outer = ttk.Frame(self.content)
        outer.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        canvas = tk.Canvas(outer, bg=PANEL, highlightthickness=0, bd=0)
        canvas.grid(row=0, column=0, sticky='nsew')
        bar = ttk.Scrollbar(outer, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        frame = ttk.Frame(canvas, padding=padding)
        window = canvas.create_window(0, 0, window=frame, anchor='nw')

        def fit(_event=None):
            width, height = canvas.winfo_width(), frame.winfo_reqheight()
            canvas.itemconfigure(window, width=width)
            if height > canvas.winfo_height():
                canvas.configure(scrollregion=(0, 0, width, height + self.px(24)))
                bar.grid(row=0, column=1, sticky='ns')
            else:
                canvas.configure(scrollregion=(0, 0, width, height))
                bar.grid_remove()
                canvas.yview_moveto(0)
        frame.bind('<Configure>', fit)
        canvas.bind('<Configure>', fit)
        self.pages[name] = outer
        self.scrollers[name] = canvas
        return frame

    def page(self, name, title, subtitle):
        """A settings page: its title, a line under it, then rows (grid, two columns)."""
        frame = self.scrolling(name, (self.px(32), self.px(26), self.px(32), self.px(16)))
        self.ttk.Label(frame, text=title.upper(), style='Heading.TLabel').grid(row=0, column=0, columnspan=2, sticky='w')
        self.ttk.Label(frame, text=subtitle, style='Muted.TLabel').grid(row=1, column=0, columnspan=2, sticky='w')
        frame.next_row = 2
        return frame

    def section(self, parent, title, column=0, columnspan=2):
        row = parent.next_row
        self.ttk.Label(parent, text=title.upper(), style='Section.TLabel').grid(
            row=row, column=column, columnspan=columnspan, sticky='w', pady=(self.px(22), 0))
        self.tk.Frame(parent, bg=LINE, height=self.px(1)).grid(row=row + 1, column=column, columnspan=columnspan,
                                                               sticky='we', pady=(self.px(2), self.px(8)))
        parent.next_row = row + 2

    def row(self, parent, text, widget, hint=None):
        r = parent.next_row
        self.ttk.Label(parent, text=text).grid(row=r, column=0, sticky='w', pady=self.px(5), padx=(0, self.px(24)))
        widget.grid(row=r, column=1, sticky='w')
        parent.next_row = r + 1
        if hint:
            self.ttk.Label(parent, text=hint, style='Muted.TLabel', wraplength=self.px(560), justify='left').grid(
                row=parent.next_row, column=1, sticky='w', pady=(0, self.px(6)))
            parent.next_row += 1

    def choice(self, parent, options, current, width=30, var=None):
        var = var or self.tk.StringVar(value=next((label for label, value in options if value == current), options[0][0]))
        box = self.ttk.Combobox(parent, textvariable=var, values=[label for label, _ in options], state='readonly',
                                width=width)
        return var, box

    def check(self, parent, var):
        return self.ttk.Checkbutton(parent, variable=var)

    def slider(self, parent, var, low, high):
        holder = self.ttk.Frame(parent)
        self.ttk.Scale(holder, from_=low, to=high, orient='horizontal', variable=var, length=self.px(240),
                       command=lambda _v: var.set(int(float(_v)))).pack(side='left')
        self.ttk.Label(holder, textvariable=var, width=4).pack(side='left', padx=(self.px(10), 0))
        return holder

    # ---- the Play page ------------------------------------------------------------------------
    def build_play(self):
        tk, ttk = self.tk, self.ttk
        page = self.scrolling('play')
        self.banner = tk.Canvas(page, height=self.px(330), bg=BG, highlightthickness=0, bd=0)
        self.banner.pack(fill='x')
        self.banner.bind('<Configure>', lambda _e: self.draw_banner())
        self.choose_button = ttk.Button(self.banner, text='Choose the GODZILLA folder…', command=self.choose_game)
        body = ttk.Frame(page, padding=(self.px(30), self.px(10), self.px(30), self.px(10)))
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        self.version_label = ttk.Label(body, text='', style='Version.TLabel')
        self.version_label.grid(row=0, column=0, columnspan=2, sticky='w')

        ready = ttk.Frame(body)
        ready.grid(row=1, column=0, sticky='nwe', padx=(0, self.px(30)))
        ready.next_row = 0
        self.section(ready, 'Ready check')
        self.checks = ttk.Frame(ready)
        self.checks.grid(row=ready.next_row, column=0, columnspan=2, sticky='w')
        folder = ttk.Frame(ready)
        folder.grid(row=ready.next_row + 1, column=0, columnspan=2, sticky='w', pady=(self.px(10), 0))
        ttk.Button(folder, text='Change the game folder…', command=self.choose_game).pack(side='left')
        ready.next_row += 2
        self.build_sync(ready)

        quick = ttk.Frame(body)
        quick.grid(row=1, column=1, sticky='nwe')
        quick.next_row = 0
        self.section(quick, 'Quick settings')
        ini = self.ini
        self.mode_var, box = self.choice(quick, DISPLAY_MODES, ini.get('display_mode', 'windowed'), width=24)
        self.row(quick, 'Display mode', box)
        from graphics_options import RESOLUTIONS, resolution_label
        self.resolution_pairs = tuple((resolution_label(name), name) for name in RESOLUTIONS)
        current = ini.get('render_resolution', 'native')
        self.resolution_var, box = self.choice(quick, self.resolution_pairs,
                                               current if current in RESOLUTIONS else 'native', width=24)
        self.row(quick, 'Render resolution', box)
        self.vsync_var = tk.BooleanVar(value=ini.get('vsync', '1') != '0')
        self.row(quick, 'VSync', self.check(quick, self.vsync_var))
        self.match_refresh_var = tk.BooleanVar(value=ini.get('match_refresh', '1') != '0')
        self.row(quick, 'Match refresh rate', self.check(quick, self.match_refresh_var))

    def ready_lines(self):
        """(mark, text, colour) of each line of the ready check."""
        folder = self.values['game_dir']
        problem = game_problem(folder)
        lines = [('✗', problem, RED) if problem else ('✓', f'GODZILLA found: {folder}', ACCENT_HI)]
        saves = DATA / 'user' / 'savedata'
        if saves.is_dir() and any(saves.rglob('SAVEDATA*')):
            lines.append(('✓', f'Saves found in {DATA / "user"}', ACCENT_HI))
        else:
            lines.append(('•', f'No saves yet: the game creates them in {Path("user", "savedata")}', MUTED))
        card = getattr(self, 'card', 'checking')
        if card == 'checking':
            lines.append(('•', 'Graphics card: checking…', MUTED))
        elif card:
            lines.append(('✓', f'Graphics card: {card}', ACCENT_HI))
        elif card == '':
            lines.append(('✗', 'Graphics card: no Vulkan 1.3 card found (update the driver)', RED))
        display = display_refresh()
        if display:
            w, h, hz = display
            text = f'Display: {w} × {h} at {hz} Hz'
            if self.match_refresh_var.get() and hz % 60 and 120 <= hz and self.mode_var.get() != 'Windowed':
                text += ' (120 Hz while playing: every frame lasts the same)'
            lines.append(('✓', text, ACCENT_HI))
        addons = self.addons_var.get() if hasattr(self, 'addons_var') else self.values['unlock_addons']
        lines.append(('✓' if addons else '•', 'Add-ons unlocked (pre-order and diorama sets)' if addons
                      else 'Add-ons locked (Game page)', ACCENT_HI if addons else MUTED))
        return lines

    def refresh_checks(self):
        for widget in self.checks.winfo_children():
            widget.destroy()
        for i, (mark, text, colour) in enumerate(self.ready_lines()):
            self.tk.Label(self.checks, text=mark, bg=PANEL, fg=colour, font=self.font(12, 'bold')).grid(
                row=i, column=0, sticky='nw', padx=(0, self.px(10)), pady=self.px(2))
            self.ttk.Label(self.checks, text=text, style='Check.TLabel', wraplength=self.px(520),
                           justify='left').grid(row=i, column=1, sticky='w', pady=self.px(2))

    def poll_card(self):
        import queue
        try:
            self.card = self.card_answer.get_nowait()
        except queue.Empty:
            self.root.after(100, self.poll_card)
            return
        self.refresh_checks()

    # ---- save sync (scripts/save_sync.py) ---------------------------------------------------------------
    def build_sync(self, parent):
        """The Play page's Save sync section: only when user/save_server.json turns sync on (or names a
        server it cannot use)."""
        self.sync_box, self.sync_shown = None, None
        if self.sync.status().phase == 'off':
            return
        self.section(parent, 'Save sync')
        self.sync_box = self.ttk.Frame(parent)
        self.sync_box.grid(row=parent.next_row, column=0, columnspan=2, sticky='we')
        parent.next_row += 1
        # Its lines wrap at the width the column shows (the window's: the Steam Deck's is 1280 pixels).
        self.sync_wrap = self.px(380)
        parent.bind('<Configure>', lambda event: self.wrap_sync(event.width), add='+')
        self.refresh_sync()

    def wrap_sync(self, width):
        self.sync_wrap = max(self.px(200), width - self.px(34))
        for label in self.sync_box.grid_slaves(column=1):
            if isinstance(label, self.ttk.Label):  # (not the buttons' row, which spans this column too)
                label.configure(wraplength=self.sync_wrap)

    def refresh_sync(self):
        """The section again when the sync's state changed: its line, a conflict's two saves and two answers,
        Try again when the server was away or something failed."""
        if not self.sync_box:
            return
        status = self.sync.status()
        running = bool(self.process and self.process.poll() is None)
        busy = bool(self.sync_thread and self.sync_thread.is_alive())
        shown = (tuple(sorted(status.__dict__.items())), running, busy)
        if shown == self.sync_shown:
            return
        self.sync_shown = shown
        tk, ttk = self.tk, self.ttk
        for widget in self.sync_box.winfo_children():
            widget.destroy()
        phase, text = status.phase, status.text
        mark, colour = {'synced': ('✓', ACCENT_HI), 'conflict': ('!', WARN), 'offline': ('•', WARN),
                        'failed': ('✗', RED)}.get(phase, ('•', MUTED))
        if running and phase != 'conflict':
            mark, colour, text = '•', ACCENT_HI, 'GODZILLA is running: its saves go up to the server as the game writes them.'
        lines = [(mark, colour, text)]
        if phase == 'conflict':
            lines.append(('', MUTED, "This device's save: " + (f'changed {status.local_when}' if status.local_when
                                                                else 'changed since the last sync')))
            lines.append(('', MUTED, f"The server's save: from {status.server_device or 'another device'} at "
                                     f'{status.server_when}' + (f' ({status.server_note})' if status.server_note else '')))
            if running:
                lines.append(('', MUTED, 'Choose which save to keep once the game closes.'))
        for i, (mark, colour, text) in enumerate(lines):
            tk.Label(self.sync_box, text=mark, bg=PANEL, fg=colour, font=self.font(12, 'bold')).grid(
                row=i, column=0, sticky='nw', padx=(0, self.px(10)), pady=self.px(2))
            ttk.Label(self.sync_box, text=text, style='Check.TLabel' if i == 0 else 'Muted.TLabel',
                      wraplength=self.sync_wrap, justify='left').grid(row=i, column=1, sticky='w', pady=self.px(2))
        buttons = []
        if phase == 'conflict' and not running:
            buttons = [("Keep this device's save", self.sync_keep), ("Use the server's save", self.sync_use)]
        elif phase in ('offline', 'failed') and not running and self.sync.on:
            buttons = [('Try again', lambda: self.sync_job(self.sync.retry))]
        if buttons:
            row = ttk.Frame(self.sync_box)
            row.grid(row=len(lines), column=0, columnspan=2, sticky='w', pady=(self.px(8), 0))
            for label, command in buttons:
                button = ttk.Button(row, text=label, command=command)
                button.pack(side='left', padx=(0, self.px(8)))
                if busy:
                    button.state(['disabled'])

    def sync_log(self, line):
        """The launcher's sync lines go into the next game log (after its first line), with their time."""
        import save_sync
        self.sync_lines = [*self.sync_lines[-59:],
                           f'[sync] launcher, {time.strftime("%H:%M:%S")}: {save_sync.private(line)}']
        if sys.stderr:
            print(self.sync_lines[-1], file=sys.stderr, flush=True)

    def sync_job(self, work):
        """A check or an answer, on its own thread (a launcher closed meanwhile still finishes it)."""
        if self.sync_thread and self.sync_thread.is_alive():
            return

        def run():
            try:
                work()
            finally:
                self.ui_calls.put(self.refresh_sync)
        self.sync_thread = threading.Thread(target=run, name='save-sync')
        self.sync_thread.start()
        self.root.after(100, self.refresh_sync)

    def poll_sync(self):
        """Keeps the section current, and asks the server again every few seconds while it is away."""
        running = bool(self.process and self.process.poll() is None)
        if not running and self.sync.retry_due() and not (self.sync_thread and self.sync_thread.is_alive()):
            self.sync_job(self.sync.check)
        self.refresh_sync()
        try:
            self.root.after(500, self.poll_sync)
        except self.tk.TclError:
            pass

    def sync_keep(self):
        from tkinter import messagebox
        other = self.sync.status().server_device or 'the other device'
        if messagebox.askyesno('Minus Two', "Keep this device's save?\n\nIt goes up to the server as the newest save. "
                                            f"The server keeps the save from {other} in its history."):
            self.sync_job(self.sync.keep_local)

    def sync_use(self):
        from tkinter import messagebox
        other = self.sync.status().server_device or 'the other device'
        if messagebox.askyesno('Minus Two', f"Use the server's save, from {other}?\n\nIt replaces this device's "
                                            'save, which is kept as a backup in user/save-sync/backups.'):
            self.sync_job(self.sync.use_server)

    def draw_banner(self):
        """The game's key art (sce_sys/pic1.png of the player's dump; none ships with the port), cropped
        to the banner and fading into the page."""
        c = self.banner
        width, height = max(c.winfo_width(), 1), max(c.winfo_height(), 1)
        if getattr(self, 'banner_key', None) == (id(self.art), width, height):
            return
        self.banner_key = (id(self.art), width, height)
        c.delete('all')
        self.banner_photo = None
        if self.art is not None:
            try:
                from PIL import Image, ImageTk
                art = self.art
                scale = max(width / art.width, height / art.height)
                size = (max(1, int(art.width * scale)), max(1, int(art.height * scale)))
                image = art.resize(size, Image.LANCZOS)
                top = max(0, int((size[1] - height) * 0.45))
                left = (size[0] - width) // 2
                image = image.crop((left, top, left + width, top + height)).convert('RGBA')
                fade = Image.new('RGBA', (width, height))
                panel = tuple(int(PANEL[i:i + 2], 16) for i in (1, 3, 5))
                start = int(height * 0.62)
                for y in range(start, height):
                    alpha = int(255 * ((y - start) / max(1, height - start)) ** 1.6)
                    fade.paste((*panel, alpha), (0, y, width, y + 1))
                self.banner_photo = ImageTk.PhotoImage(Image.alpha_composite(image, fade))
                c.create_image(0, 0, image=self.banner_photo, anchor='nw')
            except (ImportError, OSError, ValueError):
                self.banner_photo = None
        if self.banner_photo is None:
            c.create_text(width // 2, height // 2 - self.px(40), text='GODZILLA', fill=LINE,
                          font=(self.title_face, 72))
            c.create_window(width // 2, height // 2 + self.px(40), window=self.choose_button)

    def load_art(self, folder):
        """The key art of the chosen game (none before a game folder is chosen)."""
        self.art = None
        if not folder:
            return
        try:
            from PIL import Image
            path = Path(folder) / 'sce_sys' / 'pic1.png'
            if path.is_file():
                with Image.open(path) as image:
                    self.art = image.convert('RGB')
        except (ImportError, OSError):
            self.art = None

    # ---- the other pages ----------------------------------------------------------------------
    def build_graphics(self):
        page = self.page('graphics', 'Graphics', 'How the game is drawn. The game restarts with a new render resolution.')
        self.section(page, 'Image')
        _, box = self.choice(page, self.resolution_pairs, None, width=36, var=self.resolution_var)
        self.row(page, 'Render resolution', box,
                 'Draws the whole frame, interface included, at this size on the GPU. 4K suits a fast card.')
        self.anisotropy_var, box = self.choice(page, ANISOTROPY, self.ini.get('anisotropy', '0'), width=18)
        self.row(page, 'Anisotropic filtering', box, 'Sharper textures at a glancing angle.')
        self.ttk.Label(page, text='The in-game menu (Insert, or R3 + L2) has the sharpening and the overlay.',
                       style='Muted.TLabel').grid(row=page.next_row, column=0, columnspan=2, sticky='w',
                                                  pady=(self.px(18), 0))

    def build_display(self):
        tk = self.tk
        page = self.page('display', 'Display & FPS', 'The window, the refresh rate and the frame rate.')
        self.section(page, 'Window')
        _, box = self.choice(page, DISPLAY_MODES, None, width=24, var=self.mode_var)
        self.row(page, 'Display mode', box)
        self.row(page, 'VSync', self.check(page, self.vsync_var), 'Waits for the display: no tearing.')
        self.row(page, 'Match refresh rate', self.check(page, self.match_refresh_var),
                 'Borderless and fullscreen: a display whose refresh rate is not a multiple of 60 (144 Hz) runs at '
                 '120 Hz while the game runs, and the game\'s frames follow its refreshes: every frame lasts the same.')
        self.section(page, 'Frame rate')
        fps = self.ini.get('fps_limit', '60')
        self.fps_var, box = self.choice(page, FPS_LIMITS, fps if fps in ('0', '30', '60') else '60', width=24)
        self.row(page, 'Frame rate limit', box,
                 'GODZILLA runs its world in 60 steps a second: above 60 FPS it would run faster, not smoother.')
        self.show_fps_var = tk.BooleanVar(value=self.ini.get('show_fps', '0') == '1')
        self.row(page, 'Show the frame rate', self.check(page, self.show_fps_var))

    def build_game(self):
        tk = self.tk
        page = self.page('game', 'Game', 'Language, voices, add-ons, startup, cheats and the controller.')
        self.section(page, 'Game')
        # The languages of the chosen game's release (refresh_game changes them with the folder).
        title_id = game_title_id(self.values['game_dir'])
        self.languages = game_release.languages(title_id)
        self.language_var, self.language_box = self.choice(
            page, self.languages, game_release.language_for(title_id, self.values['language']), width=26)
        self.row(page, 'Game language', self.language_box,
                 'Text and subtitles, also with a save made in another language. US release: English, French, '
                 'Latin American Spanish, Brazilian Portuguese. European: English, French, German, Spanish, '
                 'Italian.')
        self.japanese_voices_var = tk.BooleanVar(value=self.ini.get('japanese_voices', '0') == '1')
        self.row(page, 'Japanese voices', self.check(page, self.japanese_voices_var),
                 'The original Japanese voice acting, with subtitles and text in the game language.')
        self.discord_var = tk.BooleanVar(value=self.ini.get('discord_status', '1') != '0')
        self.row(page, 'Discord status', self.check(page, self.discord_var),
                 'Your Discord profile shows that you are playing GODZILLA, the mode and for how long, while the '
                 'Discord app runs on this computer.')
        self.addons_var = tk.BooleanVar(value=bool(self.values['unlock_addons']))
        self.addons_var.trace_add('write', lambda *_a: self.refresh_checks())
        self.row(page, 'Unlock the add-ons', self.check(page, self.addons_var),
                 'The pre-order and diorama add-ons are unlocks of content already in the game.')
        self.section(page, 'Startup')
        self.startup_vars = {}
        for key, _, label, hint in STARTUP_PATCHES:
            self.startup_vars[key] = tk.BooleanVar(value=bool(self.values[key]))
            self.row(page, label, self.check(page, self.startup_vars[key]), hint)
        self.section(page, 'Cheats')
        self.cheat_vars = {}
        for key, label, hint in CHEATS:
            self.cheat_vars[key] = tk.BooleanVar(value=self.ini.get(key, '0') == '1')
            self.row(page, label, self.check(page, self.cheat_vars[key]), hint)
        self.ttk.Label(page, text='The in-game menu (Game tab) turns the cheats on and off while you play.',
                       style='Muted.TLabel').grid(row=page.next_row, column=0, columnspan=2, sticky='w',
                                                  pady=(self.px(6), 0))
        page.next_row += 1
        self.section(page, 'Controls')
        self.vibration_var = tk.IntVar(value=int(self.ini.get('vibration', '100') or 100))
        self.row(page, 'Controller vibration (%)', self.slider(page, self.vibration_var, 0, 100))
        self.sensitivity_var = tk.IntVar(value=int(self.ini.get('mouse_aim_sensitivity', '100') or 100))
        self.row(page, 'Mouse camera speed (%)', self.slider(page, self.sensitivity_var, 10, 200))

    def build_online(self):
        tk = self.tk
        page = self.page('online', 'Online', 'VS Mode against other players, through a community server.')
        self.section(page, 'Server')
        # An invite code pasted here fills in the server address and the registration key (parse_invite).
        self.invite_var = tk.StringVar()
        self.row(page, 'Invite code', self.ttk.Entry(page, textvariable=self.invite_var, width=34),
                 'Got an invite code (minustwo:…) from a server\'s host? Paste it here: it fills in the server '
                 'address and the registration key.')
        self.invite_status = tk.StringVar()
        self.ttk.Label(page, textvariable=self.invite_status).grid(row=page.next_row, column=1, sticky='w',
                                                                   pady=(0, self.px(6)))
        page.next_row += 1
        self.invite_var.trace_add('write', lambda *_: self.read_invite())
        self.online_server_var = tk.StringVar(value=self.values.get('online_server', ''))
        self.row(page, 'Server address', self.ttk.Entry(page, textvariable=self.online_server_var, width=34),
                 'The community server everyone plays on, as name or address, with :port when it is not 31313. '
                 'Empty: VS Mode stays offline.')
        self.section(page, 'Account')
        self.online_user_var = tk.StringVar(value=self.values.get('online_user', ''))
        self.row(page, 'Player name', self.ttk.Entry(page, textvariable=self.online_user_var, width=20),
                 '3 to 16 letters, digits, - and _. Other players see it.')
        self.online_password_var = tk.StringVar(value=self.values.get('online_password', ''))
        self.row(page, 'Password', self.ttk.Entry(page, textvariable=self.online_password_var, width=20, show='•'),
                 'Use one you use nowhere else: the server connection is not encrypted, and the password is '
                 'kept in settings.json.')
        self.online_email_var = tk.StringVar(value=self.values.get('online_email', ''))
        self.row(page, 'Email (first time only)', self.ttk.Entry(page, textvariable=self.online_email_var, width=30),
                 'With an email, the first sign-in creates the account when the name is free. '
                 'Leave it empty once the account exists.')
        self.online_secret_var = tk.StringVar(value=self.values.get('online_secret', ''))
        self.row(page, 'Registration key', self.ttk.Entry(page, textvariable=self.online_secret_var, width=20),
                 'Only for a private server whose host gave you one, to create your account.')
        self.row(page, 'Invite friends', self.ttk.Button(page, text='Copy invite code', command=self.copy_invite),
                 'Copies an invite code with the server address and registration key above, to paste in a message '
                 'to friends. Send it only to people you want on the server.')
        self.copy_status = tk.StringVar()
        self.ttk.Label(page, textvariable=self.copy_status).grid(row=page.next_row, column=1, sticky='w',
                                                                 pady=(0, self.px(6)))
        page.next_row += 1
        self.section(page, 'Matches')
        self.online_group_var = tk.StringVar(value=self.values.get('online_group', ''))
        self.row(page, 'Match group', self.ttk.Entry(page, textvariable=self.online_group_var, width=20),
                 'Empty: play anyone on the server. With a group name, Random VS Play only matches players who '
                 'entered the same name: friends, or everyone with the same gameplay mods.')
        self.ttk.Label(page, text='The game signs in when VS Mode opens; matches run directly between the players.',
                       style='Muted.TLabel').grid(row=page.next_row, column=0, columnspan=2, sticky='w',
                                                  pady=(self.px(6), 0))
        page.next_row += 1
        self.online_version_var = tk.StringVar(value=online_version_note(self.values['game_dir']))
        self.ttk.Label(page, textvariable=self.online_version_var, style='Muted.TLabel',
                       wraplength=self.px(760)).grid(row=page.next_row, column=0, columnspan=2, sticky='w',
                                                     pady=(self.px(6), 0))
        page.next_row += 1

    def read_invite(self):
        """The Invite code field changed: a code fills in the server address and the registration key."""
        text = self.invite_var.get()
        if not text.strip():
            return
        invite = parse_invite(text)
        if not invite:
            self.invite_status.set('That is not an invite code: one starts with minustwo:')
            return
        server, secret = invite
        self.online_server_var.set(server)
        self.online_secret_var.set(secret)
        self.invite_status.set(f'Filled in: server {server}' + (', with its registration key.' if secret else '.')
                               + ' Now your player name and password, then Save.')
        self.invite_var.set('')

    def copy_invite(self):
        code = invite_code(self.online_server_var.get(), self.online_secret_var.get())
        if not code:
            self.copy_status.set('Enter the server address first.')
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(code)
        self.copy_status.set(f'Copied: {code}')

    def build_controls(self):
        tk, ttk = self.tk, self.ttk
        page = self.page('controls', 'Controls', 'Keyboard and mouse. A controller works as the PS4 pad without setup.')
        page.columnconfigure(3, weight=1)
        ttk.Label(page, text='Key names as SDL names them: Space, Left Shift, Return, Mouse Left, Mouse Right, '
                             'Wheel Up, F1… The mouse also moves the camera.', style='Muted.TLabel',
                  wraplength=self.px(760)).grid(row=2, column=0, columnspan=4, sticky='w', pady=(self.px(10), self.px(10)))
        self.key_vars = {}
        for i, (action, label, default) in enumerate(KEYS):
            column = (i // 12) * 2
            var = tk.StringVar(value=self.values['keys'].get(action, default))
            self.key_vars[action] = var
            ttk.Label(page, text=label).grid(row=3 + i % 12, column=column, sticky='w', padx=(0, self.px(10)),
                                             pady=self.px(2))
            ttk.Entry(page, textvariable=var, width=14).grid(row=3 + i % 12, column=column + 1, sticky='w',
                                                             padx=(0, self.px(28)))
        ttk.Button(page, text='Default keys', command=self.default_keys).grid(row=16, column=0, sticky='w',
                                                                              pady=self.px(14))

    # ---- the Mods & patches page --------------------------------------------------------------
    def build_mods(self):
        """Loose-file mods layered over the game when it starts (scripts/mods.py), in a load order with
        a details panel for the selected mod, presets, and third-party eboot patches (patches.py)."""
        tk, ttk = self.tk, self.ttk
        page = self.scrolling('mods', (self.px(32), self.px(26), self.px(32), self.px(24)))
        page.columnconfigure(0, weight=1)
        ttk.Label(page, text='MODS & PATCHES', style='Heading.TLabel').grid(row=0, column=0, sticky='w')
        ttk.Label(page, text='Change textures, sounds and text, or the game\'s code. Your game files stay untouched.',
                  style='Muted.TLabel').grid(row=1, column=0, sticky='w')

        top = ttk.Frame(page)
        top.grid(row=2, column=0, sticky='we', pady=(self.px(16), 0))
        self.mods_enabled_var = tk.BooleanVar(value=bool(self.values.get('mods_enabled', True)))
        ttk.Checkbutton(top, text='Load mods', variable=self.mods_enabled_var,
                        command=self.refresh_mod_marks).pack(side='left')
        self.mods_count = ttk.Label(top, text='', style='Muted.TLabel')
        self.mods_count.pack(side='left', padx=(self.px(18), 0))
        ttk.Button(top, text='Refresh', command=self.refresh_mods).pack(side='right')
        ttk.Button(top, text='Open mods folder', command=lambda: self.open_folder(MODS)).pack(
            side='right', padx=(0, self.px(8)))

        head = ttk.Frame(page)
        head.grid(row=3, column=0, sticky='we', pady=(self.px(22), 0))
        ttk.Label(head, text='LOAD ORDER', style='Section.TLabel').pack(side='left')
        ttk.Label(head, text='Lower in the list wins', style='Muted.TLabel').pack(side='right')
        tk.Frame(page, bg=LINE, height=self.px(1)).grid(row=4, column=0, sticky='we', pady=(self.px(2), self.px(10)))
        self.mods_body = ttk.Frame(page)
        self.mods_body.grid(row=5, column=0, sticky='we')
        self.mods_body.columnconfigure(0, weight=1)
        left = ttk.Frame(self.mods_body)
        left.grid(row=0, column=0, sticky='new')
        self.mods_list = tk.Frame(left, bg=CARD)
        self.mods_list.pack(fill='x')
        self.conflict_line = ttk.Frame(left)
        self.conflict_line.pack(fill='x', pady=(self.px(8), 0))
        self.conflict_label = tk.Label(self.conflict_line, text='', bg=PANEL, fg=WARN, font=self.font(10),
                                       justify='left', anchor='w')
        self.conflict_label.pack(side='left')
        self.conflict_toggle = ttk.Button(self.conflict_line, text='Details', command=self.toggle_conflicts)
        self.conflict_files = ttk.Label(left, text='', style='Muted.TLabel', justify='left')
        self.conflict_files.pack(anchor='w')
        self.mod_details = tk.Frame(self.mods_body, bg=CARD, padx=self.px(16), pady=self.px(16))

        page.next_row = 6
        self.section(page, 'Presets')
        presets = ttk.Frame(page)
        presets.grid(row=page.next_row, column=0, sticky='w')
        page.next_row += 1
        self.preset_box = ttk.Combobox(presets, values=sorted(load_json(MOD_PRESETS, {})), width=26)
        self.preset_box.pack(side='left')
        for text, command in (('Load', self.load_preset), ('Save', self.save_preset), ('Delete', self.delete_preset)):
            ttk.Button(presets, text=text, command=command).pack(side='left', padx=(self.px(6), 0))
        ttk.Label(page, text='A preset keeps which mods are on and their order.', style='Muted.TLabel').grid(
            row=page.next_row, column=0, sticky='w', pady=(self.px(4), 0))
        page.next_row += 1

        self.section(page, 'Third-party patches')
        ttk.Label(page, text='shadPS4 and GoldHEN patch files (.xml) for GODZILLA 01.01, in the patches folder. They '
                             'change the game\'s code when it starts.', style='Muted.TLabel', wraplength=self.px(760),
                  justify='left').grid(row=page.next_row, column=0, sticky='w')
        page.next_row += 1
        self.patches_list = ttk.Frame(page)
        self.patches_list.grid(row=page.next_row, column=0, sticky='we', pady=(self.px(8), 0))
        page.next_row += 1
        ttk.Button(page, text='Open patches folder', command=lambda: self.open_folder(PATCHES)).grid(
            row=page.next_row, column=0, sticky='w', pady=(self.px(10), 0))
        page.next_row += 1

        self.section(page, 'Folders')
        for name, path in (('Mods', MODS), ('Patches', PATCHES)):
            self.ttk.Label(page, text=f'{name}:  {path}', style='Muted.TLabel', wraplength=self.px(760)).grid(
                row=page.next_row, column=0, sticky='w')
            page.next_row += 1
        self.mod_order, self.mod_vars, self.mod_rows = None, {}, {}
        self.patch_vars = {}
        self.selected_mod, self.conflicts_open, self.mod_conflicts = None, False, []
        self.mod_photo_key, self.mod_photo = None, None

    def open_folder(self, path):
        Path(path).mkdir(parents=True, exist_ok=True)
        open_path(path)

    def refresh_mods(self):
        """The load order (mods.json's, new mods last), the patches of this game version and their state."""
        tk, ttk = self.tk, self.ttk
        import mods
        for holder in (self.mods_list, self.patches_list):
            for widget in holder.winfo_children():
                widget.destroy()
        game = self.values['game_dir'] or None
        try:
            available = mods.discover(MODS, game)
        except (OSError, ValueError):
            available = []
        config = load_json(MODS_CONFIG, {})
        if self.mod_order is None or set(self.mod_order) != set(available):
            known = [n for n in config.get('order', []) if n in available]
            self.mod_order = known + [n for n in available if n not in known]
        if self.selected_mod not in available:
            self.selected_mod = None
        old = {n: v.get() for n, v in self.mod_vars.items()}
        self.mod_vars, self.mod_rows = {}, {}
        if not available:
            box = tk.Frame(self.mods_list, bg=CARD, pady=self.px(26))
            box.pack(fill='x')
            tk.Label(box, text='No mods yet', bg=CARD, fg=TEXT, font=(self.title_face, 16)).pack()
            tk.Label(box, text='Put mods in the mods folder: a .pac file as it is, or each mod in its own folder '
                               'or .zip, holding the game files it replaces (ch02a_00.pac, the sound folder, ...).',
                     bg=CARD, fg=MUTED,
                     font=self.font(10), wraplength=self.px(560)).pack(pady=(self.px(4), self.px(12)))
            ttk.Button(box, text='Open mods folder', command=lambda: self.open_folder(MODS)).pack()
        for index, name in enumerate(self.mod_order):
            if index:
                tk.Frame(self.mods_list, bg=LINE, height=self.px(1)).pack(fill='x')
            chosen = name == self.selected_mod
            bg = '#18222e' if chosen else CARD
            line = tk.Frame(self.mods_list, bg=bg, padx=self.px(12), pady=self.px(6))
            line.pack(fill='x')
            var = tk.BooleanVar(value=old.get(name, name not in config.get('disabled', [])))
            self.mod_vars[name] = var
            check = tk.Checkbutton(line, variable=var, image=self.check_off, selectimage=self.check_on, indicatoron=False,
                                   bd=0, bg=bg, activebackground=bg, selectcolor=bg, highlightthickness=0,
                                   relief='flat', offrelief='flat', command=self.refresh_mod_marks, cursor='hand2')
            check.pack(side='left')
            tk.Label(line, text=str(index + 1), bg=bg, fg=MUTED, font=self.font(9), width=3, anchor='e').pack(
                side='left', padx=(self.px(2), self.px(10)))
            try:
                title = mods.mod_info(MODS / name, game)['name']
            except OSError:
                title = name
            label = tk.Label(line, text=title, bg=bg, anchor='w', cursor='hand2',
                             font=self.font(11, 'bold', self.ui_bold_face) if chosen else self.font(11))
            label.pack(side='left', fill='x', expand=True)
            for widget in (line, label):
                widget.bind('<Button-1>', lambda _e, n=name: self.select_mod(n))
            ttk.Button(line, text='▼', width=2, command=lambda i=index: self.move_mod(i, 1)).pack(side='right')
            ttk.Button(line, text='▲', width=2, command=lambda i=index: self.move_mod(i, -1)).pack(
                side='right', padx=(0, self.px(4)))
            mark = tk.Label(line, text='', bg=bg, fg=WARN, font=self.font(11))
            mark.pack(side='right', padx=(0, self.px(12)))
            self.mod_rows[name] = (label, mark, chosen)
        self.refresh_mod_marks()
        self.preset_box.configure(values=sorted(load_json(MOD_PRESETS, {})))
        self.refresh_patches()

    def refresh_patches(self):
        """The third-party patches for this game version: one check box each, on as patches.json (or
        the file's isEnabled) says."""
        ttk = self.ttk
        import patches
        chosen = load_json(PATCHES_CONFIG, {})
        profile = patches.game_profile_for(self.values['game_dir']) if self.values['game_dir'] else None
        try:
            found = patches.external_patches(PATCHES, profile[2], profile[1], profile[0]) if profile else []
        except (OSError, ValueError):
            found = []
        old = {k: v.get() for k, v in self.patch_vars.items()}
        self.patch_vars = {}
        if not found:
            ttk.Label(self.patches_list, text='No patch files for this game version yet.', style='Muted.TLabel').pack(
                anchor='w')
        for key, _path, meta in found:
            on = key in chosen.get('enabled', []) or (key not in chosen.get('disabled', []) and
                                                      meta.get('isEnabled', 'false').lower() == 'true')
            var = self.tk.BooleanVar(value=old.get(key, on))
            self.patch_vars[key] = var
            author = meta.get('Author')
            text = meta.get('Name', key) + (f'  ·  {author}' if author else '') + f'   ({key.split("/")[0]})'
            ttk.Checkbutton(self.patches_list, text=text, variable=var).pack(anchor='w')
            note = (meta.get('Note') or '').strip()
            if note:
                ttk.Label(self.patches_list, text=note, style='Muted.TLabel', wraplength=self.px(700),
                          justify='left').pack(anchor='w', padx=(self.px(30), 0), pady=(0, self.px(4)))

    def refresh_mod_marks(self):
        """The count of active mods, the files two of them change (the lower one wins) and the details."""
        import mods
        active = [n for n in self.mod_order or [] if self.mod_vars[n].get()]
        try:
            found = mods.conflicts(MODS, active, self.values['game_dir'] or None)
        except (OSError, ValueError):
            found = []
        self.mod_conflicts = found
        loading = self.mods_enabled_var.get()
        total = len(self.mod_order or [])
        self.mods_count.configure(text=(f'{len(active)} of {total} active' if loading else 'Mods are off')
                                  if total else '')
        involved = {name for _path, owners in found for name in owners}
        for name, (label, mark, chosen) in self.mod_rows.items():
            on = self.mod_vars[name].get() and loading
            label.configure(fg=ACCENT_HI if chosen else TEXT if on else MUTED)
            mark.configure(text='⚠' if name in involved and loading else '')
        if not found or not loading:
            summary = ''
        elif len(found) == 1:
            summary = f'⚠ 1 file is changed by two mods: {found[0][1][-1]} wins.'
        else:
            summary = f'⚠ {len(found)} files are changed by more than one mod: the lower one in the list wins.'
        self.conflict_label.configure(text=summary)
        if summary:
            self.conflict_toggle.configure(text='Hide' if self.conflicts_open else 'Details')
            self.conflict_toggle.pack(side='left', padx=(self.px(10), 0))
        else:
            self.conflict_toggle.pack_forget()
        lines = [f'{path}:  {" > ".join(owners)}' for path, owners in found[:12]]
        if len(found) > 12:
            lines.append(f'… and {len(found) - 12} more')
        self.conflict_files.configure(text='\n'.join(lines) if self.conflicts_open and summary else '')
        self.show_mod_details()

    def toggle_conflicts(self):
        self.conflicts_open = not self.conflicts_open
        self.refresh_mod_marks()

    def select_mod(self, name):
        """A click on a mod shows its details; a second click hides them."""
        self.selected_mod = None if name == self.selected_mod else name
        self.refresh_mods()

    def move_mod(self, index, step):
        other = index + step
        if 0 <= other < len(self.mod_order):
            self.mod_order[index], self.mod_order[other] = self.mod_order[other], self.mod_order[index]
            self.refresh_mods()

    def show_mod_details(self):
        """The selected mod's picture, name, author, version, description, file count and conflicts."""
        tk, ttk, panel = self.tk, self.ttk, self.mod_details
        import mods
        for widget in panel.winfo_children():
            widget.destroy()
        panel.grid_forget()
        name = self.selected_mod
        if not name:
            return
        game = self.values['game_dir'] or None
        try:
            info = mods.mod_info(MODS / name, game)
            count = sum(1 for _file in mods.mod_files(MODS / name, game))
            has_patches = bool(mods.patch_files(MODS / name))
        except (OSError, ValueError):
            return
        width = self.px(280)
        picture = self.mod_picture(info['image'], width) if info['image'] else None
        if picture:
            tk.Label(panel, image=picture, bg=CARD, bd=0).pack(anchor='w', pady=(0, self.px(12)))
        tk.Label(panel, text=info['name'], bg=CARD, fg=TEXT, font=(self.title_face, 16), wraplength=width,
                 justify='left').pack(anchor='w')
        byline = '  ·  '.join(filter(None, (info['author'] and f'by {info["author"]}',
                                            info['version'] and f'v{info["version"]}')))
        if byline:
            tk.Label(panel, text=byline, bg=CARD, fg=MUTED, font=self.font(9)).pack(anchor='w', pady=(self.px(2), 0))
        if info['description']:
            tk.Label(panel, text=info['description'], bg=CARD, fg=TEXT, font=self.font(10), wraplength=width,
                     justify='left').pack(anchor='w', pady=(self.px(10), 0))
        facts = ('1 file' if count == 1 else f'{count} files') + ('  ·  game patches' if has_patches else '')
        tk.Label(panel, text=facts, bg=CARD, fg=MUTED, font=self.font(9)).pack(anchor='w', pady=(self.px(10), 0))
        for path, owners in [c for c in self.mod_conflicts if name in c[1]][:4]:
            others = ', '.join(o for o in owners if o != name)
            tk.Label(panel, text=f'⚠ {Path(path).name} is also in {others}: {owners[-1]} wins.', bg=CARD, fg=WARN,
                     font=self.font(9), wraplength=width, justify='left').pack(anchor='w', pady=(self.px(4), 0))
        buttons = tk.Frame(panel, bg=CARD)
        buttons.pack(anchor='w', pady=(self.px(14), 0))
        # A mod that is one .pac file lives in the mods folder itself.
        folder = MODS / name if (MODS / name).is_dir() else MODS
        ttk.Button(buttons, text='Open mod folder', command=lambda: self.open_folder(folder)).pack(side='left')
        if info['url']:
            ttk.Button(buttons, text='Website', command=lambda: open_path(info['url'])).pack(
                side='left', padx=(self.px(6), 0))
        panel.grid(row=0, column=1, sticky='n', padx=(self.px(16), 0))

    def mod_picture(self, path, width):
        """A mod's preview scaled to `width` (at most 4:3 tall), or None."""
        key = (str(path), width)
        if self.mod_photo_key != key:
            self.mod_photo_key, self.mod_photo = key, None
            try:
                from PIL import Image, ImageTk
                with Image.open(path) as image:
                    image = image.convert('RGB')
                    image.thumbnail((width, width * 3 // 4), Image.LANCZOS)
                    self.mod_photo = ImageTk.PhotoImage(image)
            except (ImportError, OSError, ValueError):
                self.mod_photo = None
        return self.mod_photo

    def save_preset(self):
        name = self.preset_box.get().strip()
        if not name:
            self.summary.configure(text='Type a name for the preset first.', fg=MUTED)
            return
        presets = load_json(MOD_PRESETS, {})
        presets[name] = {'order': list(self.mod_order or []),
                         'disabled': [n for n, v in self.mod_vars.items() if not v.get()]}
        write_json(MOD_PRESETS, presets)
        self.preset_box.configure(values=sorted(presets))
        self.summary.configure(text=f'Preset "{name}" saved.', fg=ACCENT_HI)

    def load_preset(self):
        import mods
        name = self.preset_box.get().strip()
        preset = load_json(MOD_PRESETS, {}).get(name)
        if not isinstance(preset, dict):
            return
        self.mod_order, disabled = mods.apply_preset(preset, list(self.mod_order or []))
        for mod, var in self.mod_vars.items():
            var.set(mod not in disabled)
        self.refresh_mods()
        self.preset_box.set(name)

    def delete_preset(self):
        presets = load_json(MOD_PRESETS, {})
        if presets.pop(self.preset_box.get().strip(), None) is not None:
            write_json(MOD_PRESETS, presets)
        self.preset_box.configure(values=sorted(presets))
        self.preset_box.set('')

    def save_mods(self):
        """mods.json (the order and the mods that are off) and patches.json (the third-party patches,
        keeping the choices for files that are not there now)."""
        if self.mod_order:
            write_json(MODS_CONFIG, {'order': list(self.mod_order),
                                     'disabled': [n for n, v in self.mod_vars.items() if not v.get()]})
        if self.patch_vars:
            chosen = load_json(PATCHES_CONFIG, {})
            enabled = set(chosen.get('enabled', [])) - set(self.patch_vars)
            disabled = set(chosen.get('disabled', [])) - set(self.patch_vars)
            enabled |= {k for k, v in self.patch_vars.items() if v.get()}
            disabled |= {k for k, v in self.patch_vars.items() if not v.get()}
            write_json(PATCHES_CONFIG, {'enabled': sorted(enabled), 'disabled': sorted(disabled)})

    # ---- the Achievements page ----------------------------------------------------------------
    def build_achievements(self):
        tk, ttk = self.tk, self.ttk
        outer = ttk.Frame(self.content)
        self.pages['achievements'] = outer
        head = ttk.Frame(outer, padding=(self.px(32), self.px(26), self.px(32), self.px(4)))
        head.pack(fill='x')
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text='ACHIEVEMENTS', style='Heading.TLabel').grid(row=0, column=0, columnspan=3, sticky='w')
        ttk.Label(head, text='GODZILLA\'s 45 trophies and the ones you unlocked with this port.',
                  style='Muted.TLabel').grid(row=1, column=0, columnspan=3, sticky='w')
        self.trophy_count = tk.Label(head, text='', bg=PANEL, fg=TEXT, font=(self.title_face, 30))
        self.trophy_count.grid(row=2, column=0, rowspan=2, sticky='w', pady=(self.px(14), 0), padx=(0, self.px(22)))
        self.trophy_bar = ttk.Progressbar(head, style='Trophy.Horizontal.TProgressbar', maximum=45)
        self.trophy_bar.grid(row=2, column=1, sticky='we', pady=(self.px(22), 0))
        grades = tk.Frame(head, bg=PANEL)
        grades.grid(row=3, column=1, sticky='w', pady=(self.px(6), 0))
        self.grade_labels = {}
        for grade in ('Platinum', 'Gold', 'Silver', 'Bronze'):
            tk.Label(grades, text='●', bg=PANEL, fg=GRADE_COLOURS[grade], font=self.font(10)).pack(side='left')
            label = tk.Label(grades, text='', bg=PANEL, fg=TEXT, font=self.font(10))
            label.pack(side='left', padx=(self.px(4), self.px(18)))
            self.grade_labels[grade] = label
        filters = ttk.Frame(head)
        filters.grid(row=2, column=2, rowspan=2, sticky='e', padx=(self.px(22), 0), pady=(self.px(14), 0))
        self.trophy_filter = self.tk.StringVar(value='All trophies')
        box = ttk.Combobox(filters, textvariable=self.trophy_filter, values=('All trophies', 'Unlocked', 'Locked'),
                           state='readonly', width=14)
        box.pack(side='left')
        box.bind('<<ComboboxSelected>>', lambda _e: self.refresh_achievements())
        ttk.Button(filters, text='Refresh', command=self.refresh_achievements).pack(side='left', padx=(self.px(8), 0))
        switch = ttk.Frame(head)
        switch.grid(row=4, column=0, columnspan=3, sticky='w', pady=(self.px(14), 0))
        # Kept in minustwo.ini; the in-game menu's Game tab turns it on and off while you play.
        self.achievements_var = tk.BooleanVar(value=self.ini.get('achievements', '1') != '0')
        ttk.Checkbutton(switch, text='Unlock achievements', variable=self.achievements_var).pack(side='left')
        ttk.Label(switch, text='Off: the game unlocks no trophies and shows no notices. Those already unlocked stay.',
                  style='Muted.TLabel').pack(side='left', padx=(self.px(18), 0))

        holder = ttk.Frame(outer, padding=(self.px(32), self.px(12), self.px(16), self.px(12)))
        holder.pack(fill='both', expand=True)
        self.trophy_canvas = tk.Canvas(holder, bg=PANEL, highlightthickness=0, bd=0)
        bar = ttk.Scrollbar(holder, orient='vertical', command=self.trophy_canvas.yview)
        self.trophy_list = tk.Frame(self.trophy_canvas, bg=PANEL)
        window = self.trophy_canvas.create_window(0, 0, window=self.trophy_list, anchor='nw')
        self.trophy_list.bind('<Configure>', lambda _e: self.trophy_canvas.configure(
            scrollregion=self.trophy_canvas.bbox('all')))
        self.trophy_canvas.bind('<Configure>', lambda e: self.trophy_canvas.itemconfigure(window, width=e.width))
        self.trophy_canvas.configure(yscrollcommand=bar.set)
        bar.pack(side='right', fill='y', padx=(self.px(8), 0))
        self.trophy_canvas.pack(side='left', fill='both', expand=True)
        self.scrollers['achievements'] = self.trophy_canvas
        self.trophy_icons = {}    # (game folder, id) -> PNG bytes of the dump's trophy00.trp
        self.trophy_photos = {}   # (id, locked) -> the icon as shown

    def wheel(self, event):
        """The mouse wheel scrolls the page shown (the trophy list on Achievements), not an open
        drop-down list."""
        canvas = self.scrollers.get(self.current)
        if not canvas or 'popdown' in str(event.widget):
            return
        if event.num in (4, 5):  # X11: button 4 up, 5 down
            steps = -1 if event.num == 4 else 1
        else:
            # Windows reports 120 per notch; macOS a few units per step (trackpads included).
            steps = -event.delta if sys.platform == 'darwin' else int(-event.delta / 120)
        canvas.yview_scroll(steps, 'units')

    def trophy_photo(self, trophy, png, locked):
        """The icon at 64 px (scaled); grey and dark while the trophy is locked."""
        key = (trophy, locked)
        if key not in self.trophy_photos:
            photo = None
            try:
                import io
                from PIL import Image, ImageTk
                size = self.px(64)
                image = Image.open(io.BytesIO(png)).convert('RGB').resize((size, size), Image.LANCZOS)
                if locked:
                    image = image.convert('L').point(lambda v: int(v * 0.45)).convert('RGB')
                photo = ImageTk.PhotoImage(image)
            except (ImportError, OSError, ValueError):
                photo = None
            self.trophy_photos[key] = photo
        return self.trophy_photos[key]

    def refresh_achievements(self):
        tk = self.tk
        import godzilla_trophies
        for child in self.trophy_list.winfo_children():
            child.destroy()
        folder = self.values['game_dir']
        if folder not in self.trophy_icons:
            self.trophy_icons = {folder: godzilla_trophies.read_trp_icons(
                Path(folder) / 'sce_sys' / 'trophy' / 'trophy00.trp') if folder else {}}
            self.trophy_photos = {}
        icons = self.trophy_icons[folder]
        unlocked = godzilla_trophies.read_unlocked(DATA / 'user' / 'trophies.dat')
        trophies = godzilla_trophies.TROPHIES
        got = [i for i in range(len(trophies)) if i in unlocked]
        self.trophy_count.configure(text=f'{len(got)} / {len(trophies)}')
        self.trophy_bar.configure(value=len(got), maximum=len(trophies))
        for grade, label in self.grade_labels.items():
            ids = [i for i, t in enumerate(trophies) if t[2] == grade]
            label.configure(text=f'{grade} {sum(i in unlocked for i in ids)} / {len(ids)}')
        if not icons:
            tk.Label(self.trophy_list, text='Choose the game folder on the Play page: the icons come from its '
                                            'sce_sys/trophy/trophy00.trp.', bg=PANEL, fg=MUTED, anchor='w',
                     font=self.font(10)).pack(fill='x', pady=(0, self.px(10)))
        show = self.trophy_filter.get()
        for trophy, (name, description, grade) in enumerate(trophies):
            done = trophy in unlocked
            if (show == 'Unlocked' and not done) or (show == 'Locked' and done):
                continue
            card = tk.Frame(self.trophy_list, bg=CARD)
            card.pack(fill='x', pady=(0, self.px(6)))
            tk.Frame(card, bg=GRADE_COLOURS[grade] if done else LINE, width=self.px(4)).pack(side='left', fill='y')
            photo = self.trophy_photo(trophy, icons[trophy], not done) if trophy in icons else None
            if photo:
                icon = tk.Label(card, image=photo, bg=CARD)
            else:
                icon = tk.Frame(card, bg=LINE, width=self.px(64), height=self.px(64))
            icon.pack(side='left', padx=(self.px(12), self.px(16)), pady=self.px(10))
            tag = tk.Label(card, text='UNLOCKED' if done else 'LOCKED', bg=CARD, fg=ACCENT_HI if done else MUTED,
                           font=self.font(9, 'bold'))
            tag.pack(side='right', padx=self.px(18))
            text = tk.Frame(card, bg=CARD)
            text.pack(side='left', fill='x', expand=True, pady=self.px(8))
            tk.Label(text, text=name, bg=CARD, fg=TEXT if done else '#b4c0ce', anchor='w',
                     font=self.font(12, 'bold', self.ui_bold_face)).pack(fill='x')
            tk.Label(text, text=description, bg=CARD, fg=TEXT if done else MUTED, anchor='w', justify='left',
                     wraplength=self.px(600), font=self.font(10)).pack(fill='x')
            tk.Label(text, text=grade.upper(), bg=CARD, fg=GRADE_COLOURS[grade] if done else MUTED, anchor='w',
                     font=self.font(8, 'bold')).pack(fill='x', pady=(self.px(2), 0))
        self.trophy_canvas.yview_moveto(0)

    def build_advanced(self):
        ttk = self.ttk
        page = self.page('advanced', 'Advanced', 'Folders, the game log and the shader cache.')
        self.section(page, 'Files')
        for text, command in (('Open the data folder (saves, settings, logs)', self.open_data),
                              ('Show the last game log', self.open_log),
                              ('Clear the shader cache (it is rebuilt while you play)', self.clear_cache)):
            ttk.Button(page, text=text, command=command).grid(row=page.next_row, column=0, columnspan=2, sticky='w',
                                                              pady=self.px(4))
            page.next_row += 1
        self.section(page, 'Updates')
        self.row(page, 'Version', ttk.Label(page, text=f'Minus Two {VERSION}'))
        self.check_updates_var = self.tk.BooleanVar(value=bool(self.values.get('check_updates', True)))
        self.row(page, 'Check when the launcher opens', self.check(page, self.check_updates_var))
        button = ttk.Button(page, text='Check for updates',
                            command=lambda: threading.Thread(target=self.check_update, args=(True,), daemon=True).start())
        self.row(page, '', button, None if GITHUB_REPO else 'No GitHub repository is set for updates yet.')
        if not GITHUB_REPO:
            button.state(['disabled'])
        self.section(page, 'Folders')
        for name, path in (('Port', PORT), ('Data', DATA)):
            self.row(page, name, ttk.Label(page, text=str(path), style='Muted.TLabel'))

    # ---- settings -----------------------------------------------------------------------------
    def update_summary(self):
        resolution = dict((label, name) for label, name in self.resolution_pairs).get(self.resolution_var.get(), 'native')
        mode = self.mode_var.get()
        parts = [mode, 'native 1080p' if resolution == 'native' else resolution,
                 'VSync' if self.vsync_var.get() else 'VSync off']
        display = display_refresh()
        if display and mode != 'Windowed' and self.match_refresh_var.get() and display[2] % 60 and display[2] >= 120:
            parts.append('120 Hz')
        limit = dict(FPS_LIMITS).get(self.fps_var.get(), '60')
        parts.append('30 FPS' if limit == '30' else '60 FPS')
        self.summary.configure(text='   ·   '.join(parts), fg=MUTED)
        if hasattr(self, 'checks'):
            self.refresh_checks()

    def default_keys(self):
        for action, _, default in KEYS:
            self.key_vars[action].set(default)

    def collect(self):
        self.values['language'] = dict(self.languages)[self.language_var.get()]
        self.values['unlock_addons'] = bool(self.addons_var.get())
        self.values['mods_enabled'] = bool(self.mods_enabled_var.get())
        self.values['check_updates'] = bool(self.check_updates_var.get())
        for key, var in self.startup_vars.items():
            self.values[key] = bool(var.get())
        self.values['online_server'] = self.online_server_var.get().strip()
        self.values['online_user'] = self.online_user_var.get().strip()
        self.values['online_password'] = self.online_password_var.get()
        self.values['online_email'] = self.online_email_var.get().strip()
        self.values['online_group'] = self.online_group_var.get().strip()
        self.values['online_secret'] = self.online_secret_var.get().strip()
        defaults = {a: d for a, _, d in KEYS}
        self.values['keys'] = {a: v.get().strip() for a, v in self.key_vars.items() if v.get().strip() != defaults[a]}

    def save(self, announce=True):
        self.collect()
        save_settings(self.values)
        self.save_mods()
        resolution = dict((label, name) for label, name in self.resolution_pairs).get(self.resolution_var.get(), 'native')
        write_ini({'display_mode': dict(DISPLAY_MODES)[self.mode_var.get()], 'vsync': int(self.vsync_var.get()),
                   'match_refresh': int(self.match_refresh_var.get()), 'render_resolution': resolution,
                   'anisotropy': dict(ANISOTROPY)[self.anisotropy_var.get()],
                   'fps_limit': dict(FPS_LIMITS)[self.fps_var.get()], 'show_fps': int(self.show_fps_var.get()),
                   'mouse_aim_sensitivity': self.sensitivity_var.get(), 'vibration': self.vibration_var.get(),
                   'achievements': int(self.achievements_var.get()),
                   'japanese_voices': int(self.japanese_voices_var.get()),
                   'discord_status': int(self.discord_var.get()),
                   **{key: int(var.get()) for key, var in self.cheat_vars.items()}})
        if announce:
            self.summary.configure(text='Settings saved.', fg=ACCENT_HI)
            self.root.after(2500, self.update_summary)

    def choose_game(self):
        from tkinter import filedialog
        folder = filedialog.askdirectory(title='The GODZILLA folder (eboot.bin, sce_module, sce_sys)',
                                         initialdir=self.values['game_dir'] or None)
        if folder:
            self.values['game_dir'] = str(Path(folder))
            save_settings(self.values)
            self.refresh_game()

    def refresh_game(self):
        folder = self.values['game_dir']
        problem = game_problem(folder)
        self.version_label.configure(text='' if problem else f'GODZILLA  ·  {game_version(folder)}')
        if hasattr(self, 'language_box'):
            # Another release has other languages: the list follows the folder, the choice its nearest there.
            title_id = None if problem else game_title_id(folder)
            languages = game_release.languages(title_id)
            if languages != self.languages:
                chosen = dict(self.languages).get(self.language_var.get(), self.values['language'])
                nearest = game_release.language_for(title_id, chosen)
                self.languages = languages
                self.language_box.configure(values=[name for name, _ in languages])
                self.language_var.set(next(name for name, value in languages if value == nearest))
        if hasattr(self, 'online_version_var'):
            self.online_version_var.set('' if problem else online_version_note(folder))
        self.play_button.state(['disabled'] if problem else ['!disabled'])
        self.load_art(None if problem else folder)
        self.draw_banner()
        self.refresh_checks()

    # ---- updates --------------------------------------------------------------------------------
    def poll_ui(self):
        import queue
        try:
            while True:
                self.ui_calls.get_nowait()()
        except queue.Empty:
            pass
        try:
            self.root.after(150, self.poll_ui)
        except self.tk.TclError:
            pass  # the window closed for an update

    def check_update(self, manual=False):
        """Helper thread: asks GitHub for the newest release and offers it when it is newer."""
        import shutil
        from tkinter import messagebox
        if UPDATE_DIR not in PORT.parents:
            shutil.rmtree(UPDATE_DIR, ignore_errors=True)  # an installed update's download
        try:
            version, url, checksum, page = latest_release()
        except (OSError, ValueError, KeyError) as failure:
            if manual and getattr(failure, 'code', None) == 404:  # no release yet (or no repository)
                self.ui_calls.put(lambda: messagebox.showinfo(
                    'Minus Two', f'No release has been published yet; you have version {VERSION}.'))
            elif manual:
                self.ui_calls.put(lambda error=failure: messagebox.showerror(
                    'Minus Two', f'Could not check for updates: {error}'))
            return

        def show():
            if version_tuple(version) > version_tuple(VERSION):
                self.offer_update(version, url, checksum, page)
            elif manual:
                messagebox.showinfo('Minus Two', f'You have the latest version ({VERSION}).')
        self.ui_calls.put(show)

    def offer_update(self, version, url, checksum, page):
        """A box above the sidebar's note: the new version, Update and What's new."""
        if self.update_box:
            return
        tk, ttk = self.tk, self.ttk
        box = tk.Frame(self.side, bg=CARD, highlightthickness=self.px(1), highlightbackground=ACCENT)
        self.update_label = tk.Label(box, text=f'Version {version} is available.', bg=CARD, fg=TEXT,
                                     font=self.font(10, 'bold', self.ui_bold_face), wraplength=self.px(170),
                                     justify='left')
        self.update_label.pack(anchor='w', padx=self.px(10), pady=(self.px(8), self.px(6)))
        self.update_button = ttk.Button(box, text='Update', command=lambda: self.install_update(version, url, checksum,
                                                                                                  page))
        self.update_button.pack(fill='x', padx=self.px(10))
        ttk.Button(box, text="What's new", command=lambda: open_path(page)).pack(
            fill='x', padx=self.px(10), pady=(self.px(4), self.px(10)))
        box.pack(fill='x', padx=(self.px(20), self.px(18)), pady=(0, self.px(14)), before=self.side_note)
        self.update_box = box

    def update_method(self, url):
        """How this copy takes an update: 'appimage' (the AppImage replaced), 'files' (the Windows folder, or the
        macOS apps, replaced by the new launcher), 'readonly' (one of those where it cannot write), or None (a
        source tree, or a release without this system's package): the release page then."""
        if not url:
            return None
        appimage = os.environ.get('APPIMAGE') if sys.platform not in ('win32', 'darwin') else None
        if appimage:
            return 'appimage' if os.access(Path(os.path.realpath(appimage)).parent, os.W_OK) else 'readonly'
        if FROZEN and (sys.platform == 'win32' or installation() != PORT):
            # macOS runs a downloaded app that was never moved from a read-only copy (App Translocation).
            folder = installation()
            return 'readonly' if 'AppTranslocation' in folder.parts or not os.access(folder, os.W_OK) else 'files'
        return None

    def install_update(self, version, url, checksum, page):
        """Update: downloads the new version, checks and installs it; the launcher opens again on this page
        (hand_over)."""
        from tkinter import messagebox
        method = self.update_method(url)
        if method is None:
            open_path(page)  # a source tree updates with git; a release without this system's file by hand
            return
        if method == 'readonly':
            appimage = os.environ.get('APPIMAGE') if sys.platform not in ('win32', 'darwin') else None
            folder = Path(os.path.realpath(appimage)).parent if appimage else installation()  # not the AppImage's mount
            if messagebox.askyesno(
                    'Minus Two', f'The launcher cannot write to {folder}, so it cannot replace itself there '
                                 '(on a Mac, move MinusTwo.app to Applications first). Open the release page to '
                                 'download it by hand?'):
                open_path(page)
            return
        if not messagebox.askyesno(
                'Minus Two', f'Install version {version} now? The launcher closes, installs it and opens again '
                             'where you were. Saves, settings and mods are kept.'):
            return
        self.update_button.state(['disabled'])

        def progress(percent):
            self.update_label.configure(text=f'Downloading version {version}… {percent}%')

        def failed(error):
            self.update_button.state(['!disabled'])
            self.update_label.configure(text=f'Version {version} is available.')
            messagebox.showerror('Minus Two', f'Update failed: {error}')

        def work():
            try:
                if method == 'appimage':
                    appimage = os.environ['APPIMAGE']
                    replace_appimage(url, checksum, appimage, lambda p: self.ui_calls.put(lambda: progress(p)))
                    self.ui_calls.put(lambda: self.hand_over(version, appimage=appimage))
                    return
                new = download_update(url, checksum, UPDATE_DIR, lambda p: self.ui_calls.put(lambda: progress(p)),
                                      'MinusTwo.app' if sys.platform == 'darwin' else 'MinusTwo.exe')
                self.ui_calls.put(lambda: self.hand_over(version, new=new))
            except OSError as failure:
                self.ui_calls.put(lambda error=failure: failed(error))
        self.update_failed = failed
        threading.Thread(target=work, daemon=True).start()

    def hand_over(self, version, new=None, appimage=None):
        """The update is ready: the launcher keeps its page and window for the next start (RESUME) and its
        settings, and closes; the new launcher puts itself over this installation (or the new AppImage, already
        in place, starts). While the game runs, this waits for it to close."""
        if self.process and self.process.poll() is None:
            self.pending_update = lambda: self.hand_over(version, new, appimage)
            self.update_label.configure(text=f'Version {version} is installed when the game closes.')
            return
        self.update_label.configure(text=f'Installing version {version}…')
        save_resume(self.current, self.root.geometry())
        self.collect()
        save_settings(self.values)
        try:
            if appimage:
                relaunch_appimage(appimage)
            else:
                subprocess.Popen([str(launcher_in(new)), '--install-update', str(installation()), str(os.getpid())],
                                 cwd=str(new), stdin=subprocess.DEVNULL, start_new_session=sys.platform != 'win32')
        except OSError as error:
            RESUME.unlink(missing_ok=True)
            self.update_failed(error)
            return
        self.root.destroy()

    # ---- the game -----------------------------------------------------------------------------
    def play(self):
        if self.process and self.process.poll() is None:
            return
        # The save sync's check or download ends first (10 s at most), so the game finds its save in place.
        if self.sync_thread and self.sync_thread.is_alive():
            self.play_wait = self.play_wait or time.monotonic() + 10
            if time.monotonic() < self.play_wait:
                self.summary.configure(text='Waiting for the save sync…', fg=ACCENT_HI)
                self.root.after(200, self.play)
                return
        self.play_wait = None
        if self.sync.status().phase == 'conflict':
            from tkinter import messagebox
            if not messagebox.askyesno('Minus Two', "Both this device and the server have a newer save (Play page, "
                                                    "Save sync). Play with this device's save for now?\n\nNothing goes "
                                                    'up to the server until you choose which save to keep.'):
                self.update_summary()
                return
        self.save(announce=False)
        LOG.parent.mkdir(parents=True, exist_ok=True)
        log = open(LOG, 'wb')
        # The game's run.py syncs from now on: the launcher puts no download in place until it has ended.
        self.sync.boot()
        lines, self.sync_lines = self.sync_lines, []
        try:
            self.process = start_game(self.values, log, lines)
        except OSError as error:
            log.close()
            self.sync.unboot()
            self.summary.configure(text=f'Could not start: {error}', fg=RED)
            return
        self.play_button.state(['disabled'])
        self.summary.configure(text='GODZILLA is running…  (the first start prepares the game image)', fg=ACCENT_HI)
        threading.Thread(target=self.wait, args=(self.process, log), daemon=True).start()

    def wait(self, process, log):
        code = process.wait()
        log.close()
        self.root.after(0, self.finished, code)

    def finished(self, code):
        self.play_button.state(['!disabled'])
        if self.pending_update:
            pending, self.pending_update = self.pending_update, None
            pending()
            return
        if self.sync.on:
            # What the game's run.py synced, and whether another device saved meanwhile.
            self.sync.unboot()
            self.sync_job(self.sync.check)
        if code in (0, 1, None):
            self.update_summary()
        else:
            self.summary.configure(text=f'The game stopped (code {code}): Advanced → Show the last game log.', fg=RED)

    def open_data(self):
        DATA.mkdir(parents=True, exist_ok=True)
        open_path(DATA)

    def open_log(self):
        if LOG.is_file():
            open_path(LOG)
        else:
            self.summary.configure(text='No game log yet.', fg=MUTED)

    def clear_cache(self):
        import shutil
        removed = 0
        for cache in (DATA / 'user' / 'cache', DATA / 'user' / 'shader_cache'):
            if cache.is_dir():
                shutil.rmtree(cache, ignore_errors=True)
                removed += 1
        self.summary.configure(text='Shader cache cleared.' if removed else 'There was no shader cache.', fg=MUTED)

    def close(self):
        if self.process and self.process.poll() is None:
            from tkinter import messagebox
            if not messagebox.askyesno('Minus Two', 'The game is still running. Close the launcher anyway?'):
                return
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def utf8_output():
    """run.py and the preparation scripts write UTF-8, as the processes reading them expect. The PYTHONIOENCODING
    they are given does not reach a frozen launcher (PyInstaller starts Python isolated, ignoring PYTHON*
    variables), which would otherwise write the system's code page: a game folder with non-English letters
    in its path then stopped Play on Windows."""
    for stream, errors in ((sys.stdout, 'strict'), (sys.stderr, 'backslashreplace')):
        if stream is not None and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors=errors)


def main():
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == '--install-update':
        return install_update(args[1], args[2])
    if args and args[0] in ('--script', '--run', '--play', '--prepare'):
        utf8_output()
    if len(args) >= 2 and args[0] == '--script':
        # The preparation scripts, run by run.py through this executable when frozen.
        sys.argv = args[1:]
        sys.path.insert(0, str(Path(args[1]).resolve().parent))
        runpy.run_path(args[1], run_name='__main__')
        return 0
    if args and args[0] == '--run':
        sys.argv = [str(PORT / 'run.py'), *args[1:]]
        runpy.run_path(str(PORT / 'run.py'), run_name='__main__')
        return 0
    if args and args[0] == '--play':
        return play_without_window(game_option(args[1:]))
    if args and args[0] == '--prepare':
        return prepare_without_window(game_option(args[1:]))
    if sys.platform == 'win32':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    Launcher().run()
    return 0


if __name__ == '__main__':
    sys.exit(main())
