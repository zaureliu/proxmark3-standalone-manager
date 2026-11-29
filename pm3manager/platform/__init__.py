"""Seleção do backend do sistema operacional."""

from __future__ import annotations

import sys

from pm3manager.errors import AppError


def platform_name(value: str | None = None) -> str:
    host = sys.platform if value is None else value
    if host == "win32":
        return "windows"
    if host.startswith("linux"):
        return "linux"
    raise AppError("E000", "Sistema operacional não suportado.", host)


def backend_for(name: str | None = None):
    selected = name or platform_name()
    if selected == "linux":
        from pm3manager.platform.linux import LinuxBackend

        return LinuxBackend()
    if selected == "windows":
        from pm3manager.platform.windows import WindowsBackend

        return WindowsBackend()
    raise AppError("E000", "Sistema operacional não suportado.", selected)
