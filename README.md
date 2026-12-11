# Minus Two

[![release](https://img.shields.io/github/v/release/gminustwo/minustwo?filter=v%2A&sort=semver&display_name=tag&label=release&color=orange)](https://github.com/gminustwo/minustwo/releases/latest)
[![downloads](https://img.shields.io/github/downloads/gminustwo/minustwo/total?label=downloads&color=brightgreen)](https://github.com/gminustwo/minustwo/releases)
[![Discord](https://img.shields.io/discord/1563746962220523641?label=Discord&logo=discord&logoColor=white&color=5865F2)](https://discord.gg/G9ZdrHJkTb)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/rengar)

**Minus Two** is an unofficial native PC port of **GODZILLA** (PlayStation 4, Bandai Namco / Natsume Atari, 2015)
for Windows 10 and 11, Linux and the Steam Deck, and macOS on Apple silicon (experimental:
[packaging/macos/README.md](packaging/macos/README.md)). It is a personal project, for playing a copy of the game you own.

Confirmed on the Steam Deck: it runs well at 30 FPS, rendering at 1080p.

Questions and news: the project's Discord server, https://discord.gg/G9ZdrHJkTb. Bug reports go on
[Issues](https://github.com/gminustwo/minustwo/issues), feature requests on
[Discussions](https://github.com/gminustwo/minustwo/discussions/categories/feature-requests), where others can upvote
them.

> **No game files are included.** You need a dump of your own PS4 copy: the folder with `eboot.bin`, `sce_module`
> and `sce_sys` (tested: the US release CUSA02046, versions 01.01 and 01.00, and the European release CUSA02058,
> version 01.00). For 01.01, copy the update's files over the base game's: the update's folder on its own has no
> stages. This project is not affiliated with or endorsed by
> Toho, Bandai Namco, Natsume Atari or Sony Interactive Entertainment. GODZILLA is a trademark of Toho Co., Ltd.

## How it works

The PS4 runs x86-64 code, so the game's own executable runs directly on the PC's processor: nothing is emulated on
the CPU side. A runtime written for this port replaces the PS4 system libraries the game calls (memory, threads, files,
the audio mixer, fonts, controller, saves, dialogs, PSN), and the PS4 graphics commands and shaders are translated to
Vulkan by the [shadPS4](https://github.com/shadps4-emu/shadPS4) video core. The approach and most of the
infrastructure come from [SpartanPort](https://github.com/FelipePrado0/SpartanPort), the God of War III port (see
[Credits](#credits)); what is GODZILLA's own is listed under *What this port adds*.

| Part | Where | What it does |
|---|---|---|
| Preparation | `scripts/` | Reads `eboot.bin`, applies its relocations and links the game's own `libc` and `libSceFios2` into one image |
| Loader | `src/probe.c` | Loads the image, binds its imports to the runtime and starts the game's original code |
| Runtime | `src/runtime_*.c` | The PS4 system functions: kernel, memory, threads, files, audio (AudioOut and the Ngs2 mixer), fonts, pad, saves, dialogs, services |
| GPU | `gpu/shadps4/` | The shadPS4 video core: PS4 GPU commands and shaders to Vulkan, with SpartanPort's background shader cache |
| In-game menu | `gpu/shim/` | Dear ImGui menu (Insert, or R3 + L2) with display, performance and overlay settings, cheats and Quit to desktop |
| Launcher | `launcher/minustwo_launcher.py` | Game folder, settings, controls and the Play button |

### What this port adds for GODZILLA

- **libSceNgs2**, the PS4's software audio mixer, which the game uses for all its music, voices and sound effects:
  sampler voices decoding ATRAC9 (LibAtrac9) or PCM waveform blocks with loops and repeats, streams (the voice lines,
  read from disk into a ring buffer the game refills while they play), pitch, envelopes, port volumes, matrices and
  patches between voices, the custom submixer bus, mastering voices into the game's audio outputs with a peak
  limiter, and the RIFF waveform parser (`src/runtime_ngs2.c`).
- **Rendering above 1080p**: the in-game menu's *Render resolution* (1440p, 1800p, 4K, 8K, ...) draws the whole frame,
  scene and interface, at that size on the GPU side: the game's 1080p targets get larger stand-ins, its 4x MSAA
  interface pass included (`gpu/shadps4/video_core/renderer_vulkan/vk_scene_resolution.cpp`). A narrower size (16:10,
  4:3) keeps the game's 16:9 picture at that height.
- **Ultrawide (21:9, 32:9)**: a wider *Render resolution* (2560x1080, 3440x1440, 3840x1080, 5120x1440, ...) widens the
  game's view instead of stretching it: the cameras the game sets up, and those of its menu layouts, take the
  screen's aspect (`src/runtime_aspect.c`), while menus, the HUD, text and movies stay 16:9 in the middle (the
  renderer draws them there and clips the menu layouts to it; movies get black bars).
- **Movies without stutter**: the PS4 movie player's clock followed the game's audio pulls, so frames were handed out
  one, then three display refreshes apart (shadPS4 shows the same). It now runs on a steady clock locked to the
  game's 60 Hz frame requests and waits for the sound only when the sound falls behind. Each decoded frame is
  copied into the game's frame buffers in turn when it is handed out: the game still draws the previous one for a
  refresh, and the decoder used to overwrite it with a later frame (the picture went back and forth).
- **Even frame pacing**: *Match refresh rate* (on by default) runs a display whose refresh rate is not a multiple of
  60 (144 Hz) at 120 Hz in Borderless and Fullscreen, and the emulated 60 Hz vblank ticks on every 2nd vblank of the
  display itself (`gpu/shim/mt_vblank.cpp`, D3DKMT), so every frame lasts exactly two refreshes. With VRR, or a
  display whose vblanks do not come steadily, it stays on its timer.
- **A CPU core less**: the game's render thread waits for the GPU before it reuses a command buffer by spinning on
  the GPU's end-of-pipe label, which kept a whole core busy (96% of it at 60 FPS). Its four wait loops now call into
  the port and sleep until the GPU command processor writes the label (`src/runtime_label_wait.c`,
  `gpu/shim/mt_label_wait.cpp`): the render thread uses 2% of a core, the frame rate and pacing are unchanged, and
  a 4-core machine such as the Steam Deck has the core and its power budget back. `MT_LABEL_WAIT=0` keeps the
  game's loops.
- **libSceFont** on FreeType: the game renders its subtitles glyph by glyph from the FOT-NewCinemaB font it ships,
  and the PS4 system font set is stood in for by Windows' fonts (`src/runtime_font.c`).
- Kernel event flags, the offline PSN, matchmaking, Rudp, friend list, error dialog, broadcasting, screenshot and
  Share Play contracts the game needs to start, and message dialogs shown over the game for you to answer.
- **Online VS Mode** through a self-hosted [shadNet](https://github.com/shadps4-emu/shadNet) server: matchmaking,
  the lobby, matches run directly between the players' PCs, and the leaderboards. The launcher's *Online* page
  points the game at a server; [online/README.md](online/README.md) covers playing and hosting one.
- The add-ons (the pre-order early unlocks and the diorama figure sets, whose content is in the base game) are
  reported as owned. Turn it off in the launcher, or with `MT_UNLOCK_ADDONS=0`.
- Keyboard and mouse defaults for GODZILLA's controls, mouse camera.
- **The US and European releases** (`scripts/game_release.py`). The game takes its language from the PS4 system
  language, and each release has its own: the US one (CUSA02046) English, French, Latin American Spanish and
  Brazilian Portuguese, the European one (CUSA02058) English, French, German, Spanish and Italian. The launcher's
  *Game* page lists the languages of the release in the chosen folder. The game also stores the language in its
  save (`DATA.BIN` offset 0x2a) and would keep that one; the port reads the save with the chosen language instead
  (`src/runtime_file.c`; `MT_SAVE_LANGUAGE=0` keeps the save's). Each release keeps its own saves
  (`user/savedata/1/<title ID>`).
- **Japanese voices** (the launcher's *Game* page, or the in-game menu's *Game* tab, live from the next line
  spoken): the original Japanese voice acting with the subtitles and text in the game language. Every voice line
  ships in both languages (`sound/<folder>/VOICE_<line>.at9` and `VOICE_<line>_EN.at9`); the game asks for the
  English one whenever its language is not Japanese, and the port opens the Japanese recording instead
  (`src/runtime_file.c`, `japanese_voices=1` in `minustwo.ini`).
- **Startup options** (the launcher's *Game* page, built-in patches in `patches/CUSA02046.xml`): skip the publisher
  and studio logos, skip the opening movie (it still plays as the title screen's attract movie), and skip the 1954
  tutorial stage. With *Skip tutorial*, a new game opens the main menu and *God of Destruction* starts at its first
  stage; the tutorial stays in the *God of Destruction* menu.
- **Cheats** (the in-game menu's *Game* tab, live, or the launcher's *Game* page): *No damage* and *Infinite atomic
  breath*. They hold the tuning values of the player's entry in the game's player table, which every kaiju's gauges
  are updated from each frame: Godzilla's health and his temperature refill at once (`src/runtime_cheats.c`). Only an
  instant defeat the game scripts itself still ends a stage. *Unlock all kaiju* sets the unlock flags of the 22
  kaiju's records in the save data, as the game's own unlock does: King of Kaiju and Evolution modes then offer all
  of them. The game saves them, so they stay unlocked when the cheat is turned off, and it awards *Kaiju Sighting*
  and *Kaiju Collector* for them unless achievements are off. The startup options and the cheats work in
  versions 01.01 and 01.00 of the US release and in the European release.
- **Achievements**: the trophies the game unlocks are kept in `trophies.dat` in the user folder, beside the saves,
  and listed on the launcher's *Achievements* page and in-game (F8, or R3 + R2). *Unlock achievements* (that page, or
  the in-game menu's *Game* tab) turns them off: the game then unlocks none and shows no notices.
- **Discord status**: while the Discord app runs on the same computer, your Discord profile shows that you are playing
  GODZILLA, the mode (*Main menu*, *King of Kaiju Mode*, *VS Mode (online)*) and for how long. The port talks only to
  the Discord app on your computer, through its local pipe (`src/runtime_discord.c`). The mode comes from the files the
  game opens for each screen and from the main menu's choice (`src/runtime_state.c`), which the log also writes as
  `[state]` lines. On by default; *Discord status* on the launcher's *Game* page or the in-game menu's *Game* tab turns
  it off.
- The God of War III specific parts of SpartanPort (cheats, QTE helpers, orb multipliers, button-icon and pause-menu
  patching) are removed.

## What works

Tested on Windows 11 with a 32-thread CPU and a Vulkan 1.3 GPU, from the first start to gameplay:

- The opening movie (H.264 with its audio), the title screen, the first-start dialogs and the save data creation.
- Gameplay in the 1954 prologue: rendering at a steady 60 FPS (p99 frame time 17.6 ms), HUD, radar, tutorials,
  the operator's portrait and subtitles.
- Music, voices and sound effects through Ngs2, movie audio through AudioOut.
- 4K rendering (Render resolution 4K) at 60 FPS on an RTX 5090.
- Controller (any SDL3 gamepad as the PS4 pad) and keyboard with mouse.
- Online VS Mode (Random VS Play, 2 players) between two copies, through a local and a cloud shadNet server: the
  lobby, matches to the result screen, and the leaderboard screen.

### Known limits

- Effects at a quarter of 1080p and below (the bloom chain) keep their size above 1080p; they are blurs, so it hardly
  shows.
- On a fixed-refresh display that is not a multiple of 60 Hz (144 Hz), 60 FPS cannot be shown evenly; G-Sync /
  FreeSync or a 60 or 120 Hz desktop mode gives even motion.
- Ngs2 effects (the custom submixer's effect modules, filters, distortion, the mastering EQ) pass the sound unchanged;
  only the volumes, routing and a limiter are applied.
- The PS4 system font (SST) is replaced by Windows' Segoe UI and Japanese fonts; set `MT_SYSTEM_FONT` to other font
  files (separated by `;`) if you prefer.
- Online VS Mode needs a shadNet server (see [online/README.md](online/README.md)); without one the game sees a
  console that is not signed in to PSN, as before. Players only meet players with the same game version: get the
  01.01 update, which most players have (a 01.00 copy only meets 01.00 copies). European copies only meet European
  copies: that release's code and some of its stages differ from the US one's.
- Tested: the US release (CUSA02046) 01.01, and 01.00 for the startup options and cheats; the European release
  (CUSA02058) 01.00: the title screen, the main menu and the 1954 tutorial, the startup options, and its text in
  German and Italian. The European 01.01 update has not been tried.

## Playing

1. Build the port (below) or use a packaged copy, and open **`MinusTwo.exe`** (or run
   `python launcher/minustwo_launcher.py`).
2. On **Play**, click **Browse…** and choose your GODZILLA folder (the one with `eboot.bin`). The launcher checks it
   and shows the game's own cover picture from your dump.
3. Adjust **Settings** and **Controls** if you like, then **PLAY**. The first start prepares the game image; shaders
   are compiled the first time they are needed and cached in `user/`.

`Play MinusTwo.exe` (or `MinusTwo.exe --play`) starts the game with the saved settings without the launcher window,
for a desktop shortcut or Steam's *Add a Non-Steam Game*.

Saves, the shader cache and `user/last_run.log` are in the `user` folder next to the port; settings are in
`settings.json` (launcher) and `minustwo.ini` (display and input, also changed by the in-game menu).
Started from RecompLauncher, all of them are in its data folder for the game (`recompdata` in the game's folder,
`RECOMPLAUNCHER_DATA`) on every system; `MT_DATA_DIR` still wins when you set it.

**Your PS4 save**: a decrypted save works as it is (tested with a shadPS4 save, which holds the same files as one
exported decrypted from a PS4). With the game closed, put its `SAVEDATA00` folder (the one with `DATA.BIN`) at
`user/savedata/1/CUSA02046/SAVEDATA00` (`CUSA02058` for the European release), replacing the one there. A save
written by the 01.01 game needs a 01.01 dump: the update's notes say older versions cannot use it. The port copies
the saves it finds to `user/savedata_backups` at each start.

### Controls

Any controller works as the PS4 pad. Keyboard and mouse defaults (change them on the launcher's **Controls** page):

| Key | PS4 button | In GODZILLA |
|---|---|---|
| W A S D | left stick | walk |
| Q / E | L1 / R1 | turn left / right |
| Mouse, arrow keys | right stick | camera |
| Left click | Square | normal attack |
| Right click | Triangle | strong attack |
| Space / Left Shift | Cross / Circle | |
| R / F | L2 / R2 | |
| Z / C | L3 / R3 | |
| Return | Options | pause |
| Tab, Backspace | touchpad | |
| I J K L | d-pad | |
| Insert | | the port's menu (R3 + L2 on a controller) |

## Building from source

Windows, with [MSYS2](https://www.msys2.org) and its **CLANG64** environment:

```bash
pacman -S --needed git patch \
  mingw-w64-clang-x86_64-{toolchain,cmake,ninja,pkgconf,python} \
  mingw-w64-clang-x86_64-{vulkan-headers,vulkan-loader,vulkan-memory-allocator,glslang} \
  mingw-w64-clang-x86_64-{sdl3,fmt,boost,robin-map,xxhash,ffmpeg,zydis,freetype} \
  mingw-w64-clang-x86_64-{spirv-tools,spirv-headers,spirv-cross}
git submodule update --init --recursive
bash build.sh                       # out/minustwo.exe
bash packaging/windows/package.sh   # dist/minustwo-windows/ and its zip (needs a python.org Python)
```

Without the launcher, from a plain Windows Python:

```powershell
$env:MT_GAME_DIR = 'D:\Games\CUSA02046'
python run.py
```

Linux and the Steam Deck (an AppImage), on Ubuntu 24.04: its glibc 2.39 is the oldest the AppImage then needs
(SteamOS, Debian 13, Fedora, Ubuntu 24.04 or newer). WSL's Ubuntu 24.04 works too.

```bash
# once: Ubuntu packages (root) and what 24.04 lacks (SDL3, Vulkan 1.4 headers, VMA) in a folder of your own
PREFIX=$HOME/.local/minustwo-deps bash packaging/linux/ci-deps.sh
MT_DEPS=$HOME/.local/minustwo-deps MT_LTO=OFF bash build.sh   # out/minustwo, out/gpu/libmtgpu.so
bash packaging/linux/build.sh       # dist/minustwo-x86_64.AppImage and its .sha256
```

`./run.sh` starts a Linux build without the AppImage; `./run.sh --software` uses Mesa's software Vulkan
(lavapipe), slow but enough to see the game boot on a machine without a usable GPU.

macOS (Apple silicon, macOS 26 or newer, Rosetta 2): `brew install cmake ninja pkgconf nasm glslang llvm
spirv-tools spirv-llvm-translator`, then `bash build.sh`; the first build also builds the x86-64 libraries and the
KosmicKrisp Vulkan driver into `out/macos-deps`. Details and the current status are in
[packaging/macos/README.md](packaging/macos/README.md).

### Releases and updates

The launcher checks the latest release of the GitHub repository in `GITHUB_REPO`
(`launcher/minustwo_launcher.py`, `owner/name`; the repository must be public, empty turns the check off) and
offers it when its tag is a higher version than `VERSION` in the same file. To publish a version:

1. Raise `VERSION` (for example to `1.2.0`) and commit.
2. Build each package on its own system, since none cross-builds:
   - Windows: `bash build.sh` and `bash packaging/windows/package.sh` give `dist/minustwo-windows.zip` and
     `dist/minustwo-windows.zip.sha256`.
   - Linux: the AppImage and its `.sha256` (above).
   - macOS: `bash build.sh` and `bash packaging/macos/package.sh` give `dist/minustwo-macos.zip` and
     `dist/minustwo-macos.zip.sha256`.
3. On GitHub, create a release tagged `v1.2.0` and attach the six files. Each launcher takes its own system's
   package by name (`PACKAGE_SUFFIX`). It refuses a download without the `.sha256` beside it, or one that does
   not match it.

A newer release shows up as a box at the bottom left of the launcher; nothing is installed until the player
clicks "Update". On Windows, "Update" downloads the zip, checks it, and the new `MinusTwo.exe` (`--install-update`)
copies itself over the installation once the launcher has closed, never the player's files (`USER_FILES`: `user`,
settings, mods), then opens it. On macOS it does the same with the macOS zip (unpacked with `ditto`): the new
`MinusTwo.app` replaces the old one, and `Play MinusTwo.app` when it is beside it, each copied next to the old
one and swapped in by renames (the player's files are in `~/Library/Application Support/MinusTwo`). An app that
macOS runs from a read-only copy (one never moved out of the folder it was unzipped in) cannot replace itself,
so the launcher offers the release page instead. In the AppImage, it downloads the new AppImage beside the
running one, checks it and renames it over it (the player's files are in `~/.local/share/minustwo`), then starts
it. In each case the new launcher opens on the page and at the window position the old one had
(`resume.json` in the data folder). Clicked while the game runs, the update is downloaded and installed once the
game closes. `MT_UPDATE_FEED=<URL of a release's JSON>` tries an update without publishing it.

## Tests

```bash
python -m unittest discover -s tests -p "test_*.py"     # launcher, patch selection, preparation scripts
source ./msys2-env.sh                                     # in MSYS2 CLANG64, after build.sh:
ninja -C out/gpu ngs2-test eventflag-test services-test cheats-test label-wait-test pad-map-test graphics-settings-test
out/gpu/ngs2-test.exe && out/gpu/eventflag-test.exe && out/gpu/services-test.exe && out/gpu/cheats-test.exe && out/gpu/label-wait-test.exe
```

## Tools for testing

- `python tools/autoplay.py --game <folder> --seconds 200 --press 125:cross --hold 160-190:ly=0` plays the game
  unattended: scripted pad input, answered dialogs, a screen dump every few seconds (`out/autoplay/sheet.png`) and the
  loudness of every audio output.
- `MT_NGS2_TRACE=1` logs the game's racks, voices, parameters and mixer levels; `MT_AUDIO_TRACE=1` the sound files it
  opens; `MT_AVPLAYER_TRACE=1` (2: also every request) when the movie player hands out frames; `MT_FONT_TRACE=1` its
  font calls; `MT_FRAME_STATS=1` frame rate and pacing; `MT_CAPTURE_TRIGGER=<file>` records every pass of the next
  frame; `MT_SCENE_DEBUG=<file>` (created while the game runs) prints which passes of one frame are drawn above
  1080p and why the others are not; `MT_SCENE_SIZE=<width>x<height>` overrides the render resolution.
- `MT_PRESENT_TRACE=<file>` samples every frame the game shows into `<file>` and logs its flip, its present and every
  display vblank; `python tools/present_report.py <run.log> <file> <movie.mp4>` matches those frames to the movie's
  own and tells how long each movie frame stayed on screen (with `MT_AVPLAYER_TRACE=1`, only while the movie plays).
  `MT_VBLANK_LOCK=0` keeps the emulated vblank on its timer instead of the display's vblanks.
- `MT_FILE_TRACE=1` logs every file the game opens, with the time. `python tools/fake_discord.py <name>` stands in for
  the Discord app and prints each status the game sends; start the game with `MT_DISCORD_PIPE=<name>` and
  `MT_DISCORD_APP_ID=<any id>` (scripted runs leave Discord alone without them).
- `out/minustwo.exe out/boot-linked.bin --app0 <folder> --check-imports` lists the system functions the game imports
  that the runtime does not provide (none for CUSA02046 01.01).
- `python tools/gen_import_names.py out/link.json --aerolib <shadPS4>/src/core/aerolib/aerolib.inl` names the imports
  of another build in `src/import_names.inc`.

### Notes for developers

The game chooses its display size from `sceVideoOutGetResolutionStatus` (a five-entry table from 1280x720 to
1920x1080 at `0x4ee6f0`, clamped to 1080p at `0x175be1`); lifting that clamp gives larger display buffers, but the
scene targets and the interface stay 1920x1080, drawn in a corner. So the render resolution works on the GPU side
instead: every 1920x1080 (and 960x540) render target gets a larger stand-in image, shaders see the guest's pixel
coordinates (`push_data.scene_size`), and the frame's last pass, which resolves the 4x MSAA interface target with
texel fetches at its own pixel, reads that target's multisampled stand-in at the stand-in's own coordinates
(`Rasterizer::host_fetch`).

The game's sampler rack is created without options and the game uses as many voices as `sceNgs2RackGetInfo`
reports; the runtime gives such a rack 256. Voice lines are streams: play and pause before the data, the first part
of a 16 KiB ring buffer (blocks flag 1), then each refilled part with its own address (flag 3); ATRAC9 superframes
that the ring's end splits are joined.

## Credits

- **SpartanPort** by Felipe Prado — the God of War III port this one is built from: the loader, the runtime, the
  launcher's design and the packaging. It is itself a fork of **Supermedo**'s Windows port of **deadinside28**'s
  [bloodborne_pc](https://github.com/deadinside28/bloodborne_pc).
- **shadPS4 team** — the [shadPS4](https://github.com/shadps4-emu/shadPS4) video core that translates the GPU work,
  and the reference for the PS4 libraries' behaviour (NID tables, sceFont and AppContent conventions).
- **cuesta4** — the shadPS4 rendering fixes SpartanPort carries.
- **P.T. for PC** (Hallway Engine) — the other port this project looked at for its approach and presentation.
- [LibAtrac9](https://github.com/Thealexbarney/LibAtrac9), [FreeType](https://freetype.org),
  [FFmpeg](https://ffmpeg.org), [SDL3](https://github.com/libsdl-org/SDL), [Dear ImGui](https://github.com/ocornut/imgui),
  [sirit](https://github.com/shadps4-emu/sirit), [magic_enum](https://github.com/Neargye/magic_enum),
  [miniz](https://github.com/richgel999/miniz), [xbyak](https://github.com/herumi/xbyak),
  [Vulkan Memory Allocator](https://github.com/GPUOpen-LibrariesAndSDKs/VulkanMemoryAllocator),
  [FSR-Vulkan](https://github.com/FireBurn/FSR-Vulkan), [MSYS2](https://www.msys2.org), [LLVM](https://llvm.org) and
  [Pillow](https://python-pillow.org).

## License

GNU GPL v2 or later ([LICENSE](LICENSE)), as SpartanPort. Third-party components keep their own licenses.

## AI disclosure

This port was made with an AI coding assistant (Claude), working from SpartanPort's source, shadPS4's library
references and the game's own behaviour observed in test runs.
