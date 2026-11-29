"""Adaptador do fluxo existente do ProxSpace."""

from pathlib import Path

from pm3manager.build.compiler import CLIENT_REL, client_ready, run_build
from pm3manager.client.launcher import launch_client
from pm3manager.flash.flasher import flash_script, plan_flash, verify_script
from pm3manager.hardware.detector import classify_ports, match_after_reboot
from pm3manager.hardware.serial_lock import port_is_free
from pm3manager.proxspace.locator import locate
from pm3manager.proxspace.shell import ProxSpaceShell
from pm3manager.textutil import normalize_com


class WindowsBackend:
    label = "ProxSpace"
    port_label = "Porta COM"
    native = False
    state_directory = "state"
    path_field = "proxspace_root"
    client_label = "proxmark3.exe"
    client_artifacts = (CLIENT_REL,)

    @staticmethod
    def load_environment(prefs):
        saved = prefs.proxspace_root.strip()
        return locate(Path(saved) if saved else None, repo_dirname=prefs.repo_dirname)

    executor = ProxSpaceShell
    detect = staticmethod(classify_ports)
    client_ready = staticmethod(client_ready)
    build = staticmethod(run_build)
    plan_flash = staticmethod(plan_flash)
    launch = staticmethod(launch_client)
    port_free = staticmethod(port_is_free)
    reconnect = staticmethod(match_after_reboot)

    @staticmethod
    def port_error(port):
        return ""

    @staticmethod
    def toolchain(shell):
        return shell.run_script(
            "#!/bin/bash\nset -eu\narm-none-eabi-gcc --version\n", timeout=60
        )

    @staticmethod
    def flash(env, shell, port, image, on_line):
        return shell.run_script(
            flash_script(env.repo_msys, port), timeout=300, on_line=on_line
        )

    @staticmethod
    def verify(env, shell, port, on_line):
        return shell.run_script(
            verify_script(env.repo_msys, port), timeout=120, on_line=on_line
        )

    @staticmethod
    def check_flash_port(plan, port_free):
        try:
            port = normalize_com(plan.port_arg or plan.device.port)
        except ValueError:
            return ""
        free, reason = port_free(port)
        return reason if not free and "em uso" in reason.lower() else ""
