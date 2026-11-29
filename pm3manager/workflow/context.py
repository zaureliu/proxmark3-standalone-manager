"""Carrega o ambiente real uma vez e entrega as peças para a interface."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pm3manager.cache.store import FirmwareCache
from pm3manager.errors import BusyError
from pm3manager.models import Environment, Module
from pm3manager.modules.catalog import export_catalog, load_modules
from pm3manager.paths import data_dir, is_development_tree, project_root
from pm3manager.platform import backend_for
from pm3manager.preferences import Preferences
from pm3manager.proxspace.makefile import recover_interrupted
from pm3manager.workflow.lock import OperationLock

if TYPE_CHECKING:
    from pm3manager.platform.linux import NativeExecutor
    from pm3manager.proxspace.shell import ProxSpaceShell


def export_development_catalog(modules: list[Module]) -> None:
    """Grava o catálogo na árvore de código só no desenvolvimento.

    O executável copiado para outra pasta não escreve ao lado do .exe.
    """
    if not is_development_tree():
        return
    try:
        export_catalog(modules, project_root() / "catalog" / "modulos.json")
    except OSError:
        pass


@dataclass
class AppContext:
    env: Environment
    prefs: Preferences
    modules: list[Module]
    shell: NativeExecutor | ProxSpaceShell
    cache: FirmwareCache
    lock: OperationLock
    recovery_note: str = ""

    @classmethod
    def load(cls) -> "AppContext":
        prefs = Preferences.load()
        backend = backend_for()
        state = data_dir() / backend.state_directory
        lock = OperationLock(state / "operation.lock" if backend.native else None)
        if not lock.acquire("recovery"):
            raise BusyError()
        try:
            note = recover_interrupted(state, native=backend.native) or ""
        finally:
            lock.release()
        env = backend.load_environment(prefs)
        modules = load_modules(env)
        export_catalog(modules, data_dir() / "catalog.json")
        export_development_catalog(modules)
        return cls(
            env=env,
            prefs=prefs,
            modules=modules,
            shell=backend.executor(env, data_dir() / "tmp"),
            cache=FirmwareCache(data_dir() / "cache"),
            lock=lock,
            recovery_note=note,
        )
