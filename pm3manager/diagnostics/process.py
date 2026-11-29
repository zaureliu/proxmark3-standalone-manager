"""Executa um processo com timeout e cancelamento. Encerra a árvore de filhos."""

from __future__ import annotations

import os
import queue
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

CREATE_NO_WINDOW = 0x08000000


@dataclass
class ProcessResult:
    exit_code: int
    output: str
    timed_out: bool
    cancelled: bool


def run_process(
    command: list[str],
    *,
    cwd: str,
    timeout: float,
    cancel: threading.Event,
    popen=None,
    on_line=None,
    native: bool | None = None,
) -> ProcessResult:
    """A leitura da saída fica noutra thread para o timeout não depender de uma linha nova."""
    if native is None:
        native = sys.platform != "win32"
    factory = popen or subprocess.Popen
    options = (
        {"start_new_session": True} if native else {"creationflags": CREATE_NO_WINDOW}
    )
    process = factory(
        command,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        **options,
    )
    lines: queue.Queue[str | None] = queue.Queue()

    def _read() -> None:
        try:
            stream = process.stdout
            if stream is None:
                return
            while True:
                line = stream.readline()
                if not line:
                    break
                lines.put(line)
        finally:
            lines.put(None)

    reader = threading.Thread(target=_read, name="pm3-diag-read", daemon=True)
    reader.start()
    chunks: list[str] = []
    started = time.monotonic()
    timed_out = False
    cancelled = False
    stream_ended = False

    def stop() -> None:
        if native:
            _kill_tree(process.pid, native=True)
        else:
            _kill_tree(process.pid)

    try:
        while True:
            if cancel.is_set():
                cancelled = True
                stop()
                break
            if time.monotonic() - started > timeout:
                timed_out = True
                stop()
                break
            if stream_ended:
                if process.poll() is not None:
                    break
                cancel.wait(0.05)
                continue
            try:
                line = lines.get(timeout=0.05)
            except queue.Empty:
                if process.poll() is not None:
                    try:
                        line = lines.get(timeout=0.2)
                    except queue.Empty:
                        break
                else:
                    continue
            if line is None:
                stream_ended = True
                continue
            chunks.append(line)
            if on_line:
                on_line(line)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            stop()
            process.wait(timeout=5)
    finally:
        if process.poll() is None:
            stop()
        reader.join(timeout=2)
        if not reader.is_alive() and process.stdout is not None:
            process.stdout.close()
    output = "".join(chunks)
    if timed_out:
        output += "\nTempo esgotado.\n"
    if cancelled:
        output += "\nDiagnóstico cancelado.\n"
    return ProcessResult(process.returncode or 0, output, timed_out, cancelled)


def _kill_tree(pid: int, *, native: bool = False) -> None:
    if native:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return
    subprocess.run(
        ["taskkill", "/F", "/T", "/PID", str(pid)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
