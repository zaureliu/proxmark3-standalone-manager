"""Build e cliente nativos do checkout Iceman."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path

from pm3manager.build.compiler import FULLIMAGE_REL
from pm3manager.diagnostics.process import run_process
from pm3manager.errors import AppError
from pm3manager.flash.flasher import FlashPlan
from pm3manager.hardware.detector import classify_port
from pm3manager.hardware.serial_lock import port_is_free
from pm3manager.messages import Msg
from pm3manager.models import Confidence, Device, Environment, PortView, ShellResult
from pm3manager.preferences import Preferences
from pm3manager.proxspace.locator import _is_repo, _version_of, source_fingerprint
from pm3manager.proxspace.makefile import unmanaged_config
from pm3manager.textutil import sha256_bytes

_CLIENTS = (Path("client/proxmark3"), Path("client/build/proxmark3"))
_TTY = re.compile(r"tty(?:ACM|USB)[0-9]+")
_REQUIRED = ("armsrc/Makefile", "client/Makefile", "tools/mkversion.sh")


def validate_checkout(repo: Path) -> None:
    if not _is_repo(repo) or not all((repo / path).is_file() for path in _REQUIRED):
        raise AppError(
            "E001", "Selecione um checkout local válido do Proxmark3/Iceman.", str(repo)
        )
    managed = (
        "armsrc",
        "armsrc/obj",
        "client",
        "client/build",
        "bootrom",
        "bootrom/obj",
        "recovery",
        ".Makefile.options.cache",
        "Makefile.platform",
        "recovery/bootrom.bin",
        "recovery/recovery.bin",
        "bootrom/obj/bootrom.elf",
        FULLIMAGE_REL,
        *_CLIENTS,
    )
    for relative in managed:
        path = repo / relative
        if path.is_symlink():
            raise AppError(
                "E001", "O checkout contém um link em um caminho de build.", str(path)
            )


def build_fingerprint(repo: Path) -> str:
    validate_checkout(repo)
    platform = repo / "Makefile.platform"
    local = (
        unmanaged_config(platform.read_text(encoding="utf-8"))
        if platform.is_file()
        else ""
    )
    sources = source_fingerprint(repo, ignore_generated=True)
    return sha256_bytes(f"{sources}\n{local}".encode())


def _firmware_version(repo: Path, fallback: str) -> str:
    makefile = (repo / "armsrc/Makefile").read_text(encoding="utf-8")
    recipe = re.search(
        r"^version_pm3\.c:[^\n]*\n((?:\t[^\n]*\n)+)", makefile, re.MULTILINE
    )
    # Release checkouts can compile the bundled version file even when the banner uses Git.
    if recipe and any(
        line.strip() == "$(Q)$(CP) $< $@" for line in recipe.group(1).splitlines()
    ):
        return fallback
    output = subprocess.run(
        ["bash", "tools/mkversion.sh", "--short"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    ).stdout.strip()
    # The version generator reserves three characters for its ellipsis.
    version = output or fallback
    return version if len(version) <= 46 else version[:46] + "..."


def _client(repo: Path, *, installed: bool = False) -> str:
    for relative in _CLIENTS:
        path = repo / relative
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    if installed and (path := shutil.which("proxmark3")):
        return path
    return ""


def serial_devices(ports: list[PortView], dev: Path = Path("/dev")) -> list[Device]:
    by_target = {Path(port.device).resolve(): port for port in ports}
    found = []
    seen = set()
    for pattern in ("serial/by-id/*", "ttyACM*", "ttyUSB*"):
        paths = sorted(
            dev.glob(pattern),
            key=lambda path: ("proxmark" not in path.name.lower(), path),
        )
        for path in paths:
            try:
                target = path.resolve(strict=True)
            except (OSError, RuntimeError):
                continue
            if (
                target.parent != dev
                or not _TTY.fullmatch(target.name)
                or target in seen
            ):
                continue
            port = by_target.get(target, PortView(str(target)))
            if pattern.startswith("serial/") and "proxmark" in path.name.lower():
                port = replace(
                    port, description=f"{port.description} {path.name}".strip()
                )
            device = classify_port(replace(port, device=str(path)))
            if device is not None:
                found.append(device)
                seen.add(target)
    return found


def port_error(port: str) -> str:
    path = Path(port)
    if not path.is_absolute() or not path.is_char_device():
        return f"Dispositivo serial indisponível: {port}"
    if not os.access(path, os.R_OK | os.W_OK):
        return f"Sem permissão para {port}. Verifique o grupo dialout ou as regras udev do Iceman."
    return ""


def require_port(port: str) -> None:
    if reason := port_error(port):
        raise AppError("E106", reason)


class NativeExecutor:
    def __init__(self, env: Environment, work_dir: Path) -> None:
        self.env = env
        self.work_dir = work_dir

    def run(self, command: list[str], *, timeout: float, on_line=None) -> ShellResult:
        started = time.monotonic()
        executable = command[0]
        if not shutil.which(executable):
            raise AppError(
                "E302",
                f"Não foi possível executar {executable}.",
                "Executável indisponível.",
            )
        if stdbuf := shutil.which("stdbuf"):
            command = [stdbuf, "-oL", "-eL", *command]
        try:
            result = run_process(
                command,
                cwd=str(self.env.repo_root),
                timeout=timeout,
                cancel=threading.Event(),
                on_line=on_line,
                native=True,
            )
        except OSError as exc:
            raise AppError(
                "E302", f"Não foi possível executar {executable}.", str(exc)
            ) from exc
        return ShellResult(
            124 if result.timed_out else result.exit_code,
            result.output,
            time.monotonic() - started,
        )


class LinuxBackend:
    label = "Ambiente Linux nativo"
    port_label = "Dispositivo serial Linux"
    native = True
    state_directory = "state-linux"
    path_field = "linux_checkout"
    client_label = "proxmark3"
    client_artifacts = _CLIENTS
    executor = NativeExecutor
    detect = staticmethod(serial_devices)
    port_error = staticmethod(port_error)
    fingerprint = staticmethod(build_fingerprint)

    @staticmethod
    def load_environment(prefs: Preferences) -> Environment:
        saved = prefs.linux_checkout.strip()
        if not saved:
            raise AppError("E001", "Selecione o checkout local do Proxmark3/Iceman.")
        try:
            repo = Path(saved).expanduser().resolve()
            fingerprint = build_fingerprint(repo)
            fallback, build_time, commit = _version_of(repo)
            version = _firmware_version(repo, fallback)
            revision = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if revision.returncode == 0:
                commit = revision.stdout.strip()
            return Environment(
                proxspace_root=None,
                repo_root=repo,
                repo_msys="",
                msys_shell=None,
                version=version,
                commit=commit,
                build_time=build_time,
                external_makefile=None,
                external_makefile_text="",
                source_fingerprint=fingerprint,
                platform_name="linux",
            )
        except (
            OSError,
            RuntimeError,
            UnicodeError,
            subprocess.SubprocessError,
            AppError,
        ) as exc:
            raise AppError(
                "E001", "Não foi possível ler o checkout Iceman.", str(exc)
            ) from exc

    @staticmethod
    def client_ready(repo):
        return bool(_client(repo))

    @staticmethod
    def toolchain(shell):
        result = shell.run(["arm-none-eabi-gcc", "--version"], timeout=60)
        if result.exit_code:
            raise AppError(
                "E200", "Falha ao consultar o compilador ARM.", result.output
            )
        return result

    @staticmethod
    def build(env, shell, config, *, timeout, on_line=None):
        validate_checkout(env.repo_root)
        config.validate()
        started = time.monotonic()
        clean = shell.run(
            ["make", "fullimage/clean", "client/clean"],
            timeout=timeout,
            on_line=on_line,
        )
        if clean.exit_code:
            return clean
        jobs = min(
            8,
            len(os.sched_getaffinity(0))
            if hasattr(os, "sched_getaffinity")
            else os.cpu_count() or 1,
        )
        built = shell.run(
            ["make", f"-j{jobs}", "fullimage", "client"],
            timeout=max(1, timeout - (time.monotonic() - started)),
            on_line=on_line,
        )
        return ShellResult(
            built.exit_code, built.output, clean.duration_s + built.duration_s
        )

    @staticmethod
    def plan_flash(devices, selected):
        highs = [device for device in devices if device.confidence == Confidence.HIGH]
        if selected is None and len(highs) > 1:
            return FlashPlan(False, "E102", "Selecione um Proxmark3.", None, None)
        if selected is not None and selected.confidence != Confidence.HIGH:
            return FlashPlan(False, "E103", Msg.MODEL_UNCONFIRMED, None, selected)
        current = (
            LinuxBackend.reconnect(selected, highs)
            if selected
            else (highs[0] if highs else None)
        )
        if current is None:
            return FlashPlan(False, "E100", Msg.NOT_FOUND, None, None)
        return FlashPlan(True, "OK", Msg.PREPARE_FLASH, current.port, current)

    @staticmethod
    def reconnect(previous, devices):
        matches = [
            device
            for device in devices
            if device.confidence == Confidence.HIGH
            and device.identity_key == previous.identity_key
        ]
        same_port = [device for device in matches if device.port == previous.port]
        if same_port:
            return same_port[0]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def port_free(port):
        reason = port_error(port)
        return (False, reason) if reason else port_is_free(port)

    @staticmethod
    def check_flash_port(plan, port_free):
        free, reason = port_free(plan.port_arg)
        return "" if free else reason

    @staticmethod
    def client_args(env, port, *, installed=True):
        require_port(port)
        client = _client(env.repo_root, installed=installed)
        if not client:
            raise AppError(
                "E302", "Cliente proxmark3 indisponível. Compile o checkout primeiro."
            )
        return [client, "--port", port]

    @staticmethod
    def flash(env, shell, port, image, on_line):
        validate_checkout(env.repo_root)
        args = LinuxBackend.client_args(env, port, installed=False)
        if on_line:
            on_line(f"Gravando {image} em {port}\n")
        return shell.run(
            [*args, "--flash", "--image", str(image)], timeout=300, on_line=on_line
        )

    @staticmethod
    def verify(env, shell, port, on_line):
        args = LinuxBackend.client_args(env, port)
        checked = shell.run([*args, "-c", "hw version"], timeout=60, on_line=on_line)
        if checked.exit_code:
            return checked
        status = shell.run([*args, "-c", "hw status"], timeout=60, on_line=on_line)
        return ShellResult(
            status.exit_code,
            checked.output + status.output,
            checked.duration_s + status.duration_s,
        )

    @staticmethod
    def launch(env, port, work_dir):
        args = LinuxBackend.client_args(env, port)
        for name, option in (
            ("gnome-terminal", "--"),
            ("xfce4-terminal", "-x"),
            ("mate-terminal", "-x"),
            ("xterm", "-e"),
        ):
            if terminal := shutil.which(name):
                try:
                    return subprocess.Popen(
                        [terminal, option, *args],
                        cwd=env.repo_root,
                        start_new_session=True,
                    )
                except OSError as exc:
                    raise AppError(
                        "E302",
                        "Não foi possível abrir o terminal do cliente.",
                        str(exc),
                    ) from exc
        raise AppError(
            "E302", "Nenhum terminal compatível foi encontrado para abrir o cliente."
        )


def run_diagnostics(env, port, *, timeout, cancel):
    from pm3manager.diagnostics.commands import SAFE_COMMANDS

    try:
        args = LinuxBackend.client_args(env, port)
        deadline = time.monotonic() + timeout
        output = []
        exit_code = 0
        for command in SAFE_COMMANDS:
            result = run_process(
                [*args, "-c", command],
                cwd=str(env.repo_root),
                timeout=max(0, deadline - time.monotonic()),
                cancel=cancel,
                native=True,
            )
            output.append(result.output)
            if result.timed_out or result.cancelled:
                return (
                    result.exit_code,
                    "".join(output),
                    result.timed_out,
                    result.cancelled,
                    "",
                    SAFE_COMMANDS,
                )
            if result.exit_code:
                exit_code = result.exit_code
                output.append(f"\nPM3MANAGER_CMD_FAIL {command} {result.exit_code}\n")
        return exit_code, "".join(output), False, False, "", SAFE_COMMANDS
    except (AppError, OSError) as exc:
        return 1, "", False, cancel.is_set(), str(exc), ()
