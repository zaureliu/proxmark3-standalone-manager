# Proxmark3 Standalone Manager

Desktop application for choosing a Standalone module, compiling it with
an existing ProxSpace installation on Windows or a native Iceman checkout on
Linux Mint, and writing the resulting fullimage only
when you explicitly authorize that one operation.

The window is in Brazilian Portuguese. This repository is the manager. It
is not the Proxmark firmware, it is not ProxSpace, and it is not an official
RfidResearchGroup product.

Version 2.2.0 is the source published on `main`. The annotated tag
`v2.2.0` identifies that publication. The tags `v1.0.0`, `v2.0.0`, and
`v2.1.0` stay where they are. There is no GitHub Release for 2.2.0, and
the binary package stays `PUBLICATION: BLOCKED`.

Version 2.2.0 identifies a connected Proxmark and rates each Standalone
module against that reading, the selected Iceman checkout, and the
pipeline this application has actually validated. Compilation and flashing
stay explicit. RDV4 and PM5 stay consultive: this application still does
not flash them. See
[Automatic identification](docs/device-compatibility.md).

Source: https://github.com/zaureliu/proxmark3-standalone-manager

**Distribution: Source Code Only**

This repository distributes the original source and the files required to
install, test, and compile the application. It does not distribute a
Windows executable, a zip that contains an executable, Qt, PySide6, or
Shiboken binaries, any other third-party binary library, a compiled
firmware image, ProxSpace, an Iceman checkout, a firmware cache, RFID
dumps, logs, backups, or local preferences.

The MIT license covers only the original material. External dependencies
remain under their own licenses. Publishing or cloning this source is not
an official redistribution of Qt or of the Iceman firmware, and it is not
a Proxmark3, Iceman, ProxSpace, Qt, or PySide6 product. This project does
not own those names.

A person who builds an executable and gives that executable to anyone else
has to comply with the licenses of the dependencies that build includes.
This repository does not supply that permission for Qt or PySide6.

## Main features

- Finds a ProxSpace installation and the Iceman checkout under its `pm3`
  folder, or asks you to select the folder. It does not install either
  project.
- Lists Standalone modules from that checkout's `Makefile.hal` and marks
  them compatible, flash-dependent, uncertain, or incompatible.
- Detects a Proxmark3 serial device from the USB IDs below. Windows uses COM
  ports and Linux prefers persistent serial device links.
- Reads `hw version` and `hw status` through the official client.
- Compiles with `PLATFORM=PM3GENERIC` and `LED_ORDER=PM3EASY`. The LED
  setting selects AT91SAM7S support. It does not identify the board as an
  Easy.
- Adds `PLATFORM_EXTRAS=FLASH` only when you confirm external SPI flash.
- Reuses a fullimage cache when the version, commit, sources, toolchain,
  and configuration still match.
- Flashes only the fullimage, and only for the Apply operation you
  authorized. The bootloader is not updated. `pm3-flash-all` and
  `--unlock-bootloader` are not used.
- Keeps the checkout's `Makefile.platform` after a successful build and
  restores it after a failure or interrupted build.
- Reports a partial post-flash check as `OK210`. It does not claim the
  Standalone module was identified.
- Can diagnose an RDV4. It does not compile or flash an RDV4 image.
- Writes an operational log and can open the official client on the
  detected port.
- Includes a local script that can build a windowed Windows executable on
  the user's computer. That executable is not part of this repository and
  does not embed the firmware.
- Reports Iceman and ProxSpace updates from the official GitHub API. The
  **Atualizações** panel stays compact. **Ver detalhes** opens the full
  fields in a separate dialog. The report is informational. The application
  does not pull, compile, or flash because a newer release or commit exists.
  See [Update monitor](docs/updates.md).
- Keeps **Aplicar módulo**, **Recompilar**, **Verificar dispositivo**,
  **Abrir cliente Proxmark3**, and **Visualizar logs** outside any scroll
  area. The module description scrolls on its own.
- Adds a **Diagnóstico** tab. It reads USB identity and, only on request,
  `hw version`, `hw status`, and `hw ping`. It does not compile, flash, or
  change the Makefile. See [Diagnostics](docs/diagnostics.md).
- Adds an offline **Manual** for the 41 Standalone modules in the v4.23346
  catalog, opened with **Ver manual do módulo**. Unknown fields stay
  unknown. See [Module guide](docs/module-guide.md).
- Shows a one-line device identification on **Operações** and a
  compatibility mark, with text and an icon, on each module. The full
  catalog stays reachable. See
  [Automatic identification](docs/device-compatibility.md).

Compiling without flashing is a normal, supported action.

## Windows requirements

- 64-bit Windows with a working USB port.
- Python 3.11 or newer, with the `py` launcher. Continuous integration uses
  Python 3.11. A newer Python is not required.
- ProxSpace, including its MSYS2 shell and the GNU Arm embedded toolchain,
  already installed. This application does not install it.
- An Iceman checkout inside that ProxSpace tree. The laboratory record used
  **Iceman v4.23346**. Another checkout may load. It is not certified here.
- A Proxmark3 whose MCU the Iceman `PM3GENERIC` image can run. The tested
  board is described under Hardware Validation. Other boards are not
  certified by this project.

Runtime Python packages are PySide6 and pyserial. Pillow, PyInstaller, and
pytest are installed by `requirements.txt` for a local build and for the
test suite. The compiler, `make`, and the Proxmark client come from
ProxSpace. They are not Python dependencies. Versions and licenses:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Windows quick start

Run these commands from a new directory. They do not flash a device.

```text
git clone https://github.com/zaureliu/proxmark3-standalone-manager.git
cd proxmark3-standalone-manager
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pm3manager
```

Diagnosis, without opening the window:

```text
.venv\Scripts\python.exe -m pm3manager --self-check
```

`"ok": true` in `var\self-check.json` means ProxSpace and a checkout were
found. It does not mean firmware was written. Without ProxSpace the check
fails with `E001`.

If the window does not find ProxSpace, choose the installation folder when
asked, or use **Selecionar ProxSpace**. Then connect the Proxmark3, use
**Verificar dispositivo**, and compile with **Recompilar**. Tick the flash
authorization only when the next **Aplicar módulo** should run
`pm3-flash-fullimage`.

## Linux / Linux Mint

### Dependencies and installation

Use Python 3.11 or newer, a desktop session and a local Iceman checkout you
trust. The Manager uses PySide6 and pyserial. The native client and firmware
build use GNU make, the host C/C++ compiler, ARM GCC/Newlib, readline, Bzip2
and LZ4. The corresponding APT packages on Linux Mint 22.3 are:

```bash
sudo apt install --no-install-recommends python3-venv git build-essential pkg-config \
  gcc-arm-none-eabi binutils-arm-none-eabi libnewlib-arm-none-eabi \
  libreadline-dev libbz2-dev liblz4-dev
```

The Linux Mint 22.3 build was verified with these compiler and library
components, using a temporary toolchain for the test.

For optional features such as the Iceman client's Qt plotting and Bluetooth,
see the [Iceman Linux installation guide](https://github.com/RfidResearchGroup/proxmark3/blob/master/doc/md/Installation_Instructions/Linux-Installation-Instructions.md).
If Qt reports that its XCB plugin cannot load, check for the
`libxcb-cursor0` system package.

From the Manager repository:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -m pm3manager
```

When prompted, select the root of the local Proxmark3/Iceman checkout. To
create one, run `git clone https://github.com/RfidResearchGroup/proxmark3.git`
in a directory of your choice. Change it later under **Ambiente Linux nativo**
using **Selecionar checkout Iceman**. The Manager stores the checkout and
preferred serial device in its Linux data directory under
`${XDG_DATA_HOME:-~/.local/share}/Proxmark3StandaloneManager`.

### Serial detection and permissions

The Manager matches supported USB IDs through pyserial and checks
`/dev/serial/by-id`, then `/dev/ttyACM*`, then `/dev/ttyUSB*`. A stable
`by-id` link keeps the same selection when the kernel changes the tty number.
For example, a Proxmark3 Easy can appear as
`/dev/serial/by-id/usb-proxmark.org_proxmark3_iceman__SERIAL-if00`.
With multiple devices, choose the intended one in **Dispositivo serial Linux**.
An unrecognized USB serial adapter alone is insufficient to authorize flash.

If the port is visible but access is denied, check your group membership with
`id -nG`. To grant membership, run `sudo usermod -aG dialout "$USER"` and sign
out and back in. If the port still lacks access or ModemManager interferes,
use the checkout's [official udev rules](https://github.com/RfidResearchGroup/proxmark3/blob/master/driver/77-pm3-usb-device-blacklist-dialout.rules).
Run the Manager as your normal user.

### Build, flash and client

- **Recompilar** updates the checkout's `Makefile.platform`, cleans the
  fullimage and client targets, and runs `make -j` with bounded parallelism.
  The Iceman build generates `armsrc/obj/fullimage.elf` and the native client.
  Build and flash output is streamed to the GUI. The Manager keeps a successful
  configuration and restores the previous Makefile on a failed build.
- **Aplicar módulo** uses a compatible cached image or builds one. With flash
  explicitly authorized, the Manager passes the selected serial path and
  fullimage path to the checkout's official `proxmark3` client in flash mode.
  It checks the exit status and completion output, waits for the same device
  to return, and runs the existing post-flash verification.
- **Abrir cliente Proxmark3** opens the checkout's native client in a supported
  terminal (GNOME, Xfce, MATE or xterm). An installed `proxmark3` on the
  `PATH` is a fallback for interactive use and read-only diagnostics.

### Known limitations

This phase runs from Python source. The Linux build uses the upstream GNU
make targets and their layout. If an older bootloader changes both the USB
identity and the device link during the flash, the official client may time
out waiting for the selected serial path. Use a direct USB connection and
investigate the exact device and checkout in the logs before retrying.
A client built from a different Iceman revision can reject the installed
firmware's serial protocol. The Manager reports the mismatch during verification
and diagnostics. On Linux, this also stops the pre-flash check. Select and
compile the matching checkout before retrying. On the test device, the
`v4.23346` client communicated with firmware using protocol v11, while the
newer client expected v13. The same hardware
compatibility restrictions apply on both platforms.
Physical flash and bootloader reconnect on Linux still need hardware
validation. Build and recovery coordinate between Manager instances that share
the same data directory. External builds use the checkout directly and
should run separately.

The offscreen Qt layout test
`test_controles_operacionais_permanecem_visiveis_apos_rolagem`
fails at the Updates button containment check on both the original `main`
and the Linux support branch in the reviewed environment.

## Windows installation

The complete Windows procedure — Python, ProxSpace, the Iceman checkout,
this clone, the virtual environment, device detection, compilation, and
explicit flashing — is in [docs/install.md](docs/install.md).

Do not run `runme64.bat` as part of starting this application. Commands go
through `msys2_shell.cmd`.

### Optional local executable

The repository keeps the PyInstaller script so you can build a
one-directory folder on your own computer. That build is not an official
download.

```text
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_exe.ps1
```

The script writes `dist\Proxmark3StandaloneManager\Proxmark3StandaloneManager.exe`.
`dist\` is not part of the Git history. `DISTRIBUTION-STATUS.txt` keeps the
binary package marked `PUBLICATION: BLOCKED`. Building the folder locally
does not authorize redistribution of Qt or PySide6. Read
[docs/licensing.md](docs/licensing.md) before giving the folder to anyone
else. Checksums and the folder layout are in
[docs/packaging.md](docs/packaging.md).

## Supported hardware

| Topic | Version 2.0.0 |
| --- | --- |
| Tested MCU | AT91SAM7S512, 512 KB internal flash, external SPI flash reported as 2048 Kb |
| Image this app builds | `PM3GENERIC` only |
| 512 KB internal flash | `PLATFORM_SIZE` is left empty. `256` is not forced. |
| 256 KB internal flash | `PLATFORM_SIZE=256` is forced when the MCU text says 256 and not 512. This was not the tested board. |
| Unknown MCU | Size stays empty. The validated path is not blocked only because the MCU line is missing. |
| USB `9AC4:4B8F` | Accepted as an Iceman Proxmark3. |
| USB `2D2D:504D` | Accepted as a legacy Proxmark3. |
| USB `502D:502D` | Accepted because the driver profile calls it Easy. That label does not select a 256 KB image. |
| RDV4 | May be recognized and diagnosed (`OK202`). Version 2.2.0 can mark technical compatibility. RDV4 compilation and flashing are not implemented. Writing the PM3GENERIC image to an RDV4 is blocked. |
| PM5 | Version 2.2.0 can recognize the family from safe client text. On the analyzed v4.23346 tree, Standalone is disabled. This application does not compile or flash PM5 and does not send it a PM3 image. |
| Bluetooth or smartcard modes | Classified incompatible when the checkout says they require that hardware. |
| Bootloader | Not programmed by this application. |

More detail, including the module counts from the v4.23346 checkout, is in
[docs/compatibility.md](docs/compatibility.md).

## Hardware Validation — MattyRun

On 23 October 2026 one physical test was completed. It applies only to the
combination below.

Environment:

- Proxmark3 with MCU AT91SAM7S512
- 512 KB of internal flash
- External SPI flash of 2048 Kb
- Iceman v4.23346
- Platform `PM3GENERIC`
- HF MIFARE Classic chk/ecfill/sim — MattyRun

Procedure:

1. The module was selected in Standalone Manager.
2. The firmware was compiled and flashed from the application.
3. The device was restarted and communication was established again.
4. The device was powered independently from a power bank.
5. Standalone mode was activated on the device.
6. A MIFARE tag owned by the laboratory was copied.
7. The copied tag was emulated.
8. A smartphone recognized that emulation.

Result: this scenario worked. The record does not certify every Standalone
module, every tag type, or every Proxmark3 model. The application still
reports the automatic post-flash check as partial validation (`OK210`). A
human test is not something the program can see, and the program does not
store tag contents.

Test only equipment, tags, and systems that you own or that you are
explicitly authorized to test. This document does not include tag data,
keys, dumps, or identifiers from that test.

## Update monitor

The application watches the official Iceman and ProxSpace GitHub repositories.
The compact **Atualizações** panel shows a notice and a short summary.
**Ver detalhes** opens a separate dialog. **Configurações** is in that
dialog, not on the compact strip. The monitor does not install updates, does
not run `git pull`, and does not flash. There is no **Atualizar agora**
button. See [docs/updates.md](docs/updates.md).

## Tests

From the repository root, after the Quick start install:

```text
.venv\Scripts\python.exe -m compileall -q pm3manager tests scripts
.venv\Scripts\python.exe -m pytest tests
```

Tests that need a ProxSpace folder next to the project, with the
`proxmark3-v4.23346` checkout, are skipped when that checkout is absent.
Continuous integration has no ProxSpace and no Proxmark3. It installs
`requirements.txt`, runs `compileall`, and runs pytest. It does not flash
and it does not publish an executable.

## Further documentation

- [Installation](docs/install.md)
- [Compatibility](docs/compatibility.md)
- [Diagnostics](docs/diagnostics.md)
- [Standalone module guide](docs/module-guide.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Update monitor](docs/updates.md)
- [Licensing](docs/licensing.md)
- [Packaging](docs/packaging.md)
- [Contributing](CONTRIBUTING.md)

Screenshots are not in the tree. The reason is
[docs/screenshots/README.md](docs/screenshots/README.md).

## Compilation, flashing, and OK210

**Aplicar módulo** runs off the UI thread. It checks compatibility, reuses
the cache or runs `make clean` and `make -j` inside ProxSpace, and restores
`Makefile.platform` afterwards. If flashing is not authorized, it stops with
`OK100`. The device is unchanged.

If flashing is authorized, it runs `./pm3-flash-fullimage` once. The
confirmation already shown when you ticked the box is not repeated. It then
waits for the device to reappear and runs `hw version` and `hw status`.

**Recompilar** always rebuilds and never flashes. **Verificar dispositivo**
never flashes. Neither button consumes a pending flash authorization. The
checkbox starts cleared every time the application opens. A value left in
`preferences.json` is ignored and rewritten as false.

`OK210` means all of the following happened:

- the flash script reported `All done`
- the device reconnected
- the client could talk to it again
- the firmware version matches the checkout

It does **not** mean the Standalone module was confirmed. On the tested
Iceman version, `hw version` and `hw status` do not reliably name the
active module. `OK200` is reserved for a laboratory proof, and the
application does not emit it.

Nothing is flashed at startup or because a preference file says so. The
only flash command is `pm3-flash-fullimage`. The device bootloader is not
programmed. Common error codes are in
[docs/troubleshooting.md](docs/troubleshooting.md).

## Limitations

- The project is distributed as source only. ProxSpace and the Iceman
  firmware are not included.
- Compatibility depends on the connected hardware and on the Iceman checkout
  you already have. One module, MattyRun, has one laboratory record. The
  other modules do not.
- RDV4 compilation and flashing are not implemented.
- `OK210` remains a partial check. It is not proof that every module works.
- The update monitor reports official releases and commits. It does not
  install them, and a newer release is not assumed to be compatible.
- The application does not run on macOS or Linux.
- A locally built Windows folder is not a public release. Generating it
  does not authorize redistribution of Qt, PySide6, or the other libraries
  under that folder. See [docs/licensing.md](docs/licensing.md).

## License and credits

The original application code is under the MIT license. Copyright (c) 2026 Anderson A. Justino.
See [LICENSE](LICENSE). That grant does not relicense
Qt, PySide6, or the other components named in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

- Iceman firmware, RfidResearchGroup:
  https://github.com/RfidResearchGroup/proxmark3
- Standalone mode notes:
  https://github.com/RfidResearchGroup/proxmark3/wiki/Standalone-mode
- ProxSpace, the Windows build environment this program drives but does not
  include: https://github.com/Gator96100/ProxSpace
- Qt for Python (PySide6): https://doc.qt.io/qtforpython/
- pyserial: https://github.com/pyserial/pyserial
- PyInstaller: https://pyinstaller.org/

Proxmark3, Iceman, the RfidResearchGroup name, ProxSpace, Qt, and PySide6
are not owned by this project. Qt is a trademark of its owner. This
application is an independent, unofficial tool. It calls those projects on
the machine where you installed them. It does not redistribute them.
