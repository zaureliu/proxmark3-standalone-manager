from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pm3manager.build.compiler import FULLIMAGE_REL
from pm3manager.errors import AppError
from pm3manager.models import BuildConfig, PortView, ShellResult
from pm3manager.platform import backend_for, platform_name
from pm3manager.platform.linux import (
    LinuxBackend,
    NativeExecutor,
    serial_devices,
    validate_checkout,
)
from pm3manager.preferences import Preferences
from pm3manager.proxspace.locator import source_fingerprint
from pm3manager.proxspace.makefile import MakefileSession, recover_interrupted
from tests.fakes import FakeShell, device, make_env, module

linux_only = pytest.mark.skipif(
    sys.platform != "linux", reason="Semântica de dispositivos Linux"
)


def test_runtime_platform():
    assert platform_name("linux") == "linux"
    assert platform_name("win32") == "windows"
    assert backend_for().native == sys.platform.startswith("linux")
    with pytest.raises(AppError, match="Sistema operacional"):
        platform_name("darwin")


def test_windows_backend_keeps_existing_msys_and_com(tmp_path):
    env = make_env(tmp_path)
    backend = backend_for("windows")
    shell = FakeShell(env.repo_root)
    assert (
        backend.build(
            env, shell, BuildConfig("PM3GENERIC", "LF_SAMYRUN"), timeout=60
        ).exit_code
        == 0
    )
    assert "cd /pm3/proxmark3-test" in shell.scripts[0]
    assert "make clean" in shell.scripts[0] and "make -j" in shell.scripts[0]
    pm3 = device(port="COM12", vid=0x502D, pid=0x502D)
    plan = backend.plan_flash([pm3], pm3)
    backend.flash(env, shell, plan.port_arg, env.repo_root / FULLIMAGE_REL, None)
    assert "./pm3-flash-fullimage -p COM12" in shell.scripts[-1]
    backend.verify(env, shell, "COM12", None)
    assert "./pm3 -p COM12 -c 'hw version'" in shell.scripts[-1]
    assert backend.client_ready(env.repo_root)


@pytest.fixture
def checkout(tmp_path):
    repo = tmp_path / "Iceman com espaços"
    make_env(tmp_path).repo_root.rename(repo)
    (repo / "tools").mkdir()
    for file in ("armsrc/Makefile", "client/Makefile", "tools/mkversion.sh"):
        (repo / file).touch()
    (repo / "common/default_version_pm3.c").write_text(
        '"Iceman/master/unknown", "1970", "no sha256"'
    )
    return repo


def test_linux_checkout_validation_and_loading(checkout, monkeypatch):
    (checkout / "armsrc/Makefile").write_text(
        "version_pm3.c: default_version_pm3.c .FORCE\n"
        "\t$(Q)$(SH) ../tools/mkversion.sh $@ || $(CP) $< $@\n",
    )
    run = Mock(
        side_effect=[
            SimpleNamespace(stdout="Iceman/master/test\n"),
            SimpleNamespace(stdout="d" * 40 + "\n", returncode=0),
        ]
    )
    monkeypatch.setattr("pm3manager.platform.linux.subprocess.run", run)
    env = LinuxBackend.load_environment(Preferences(linux_checkout=str(checkout)))
    assert env.repo_root == checkout
    assert env.proxspace_root is None and env.msys_shell is None
    assert env.version == "Iceman/master/test"
    assert env.commit == "d" * 40
    assert run.call_args_list[0].kwargs["cwd"] == checkout
    (checkout / "client/Makefile").unlink()
    with pytest.raises(AppError, match="checkout local válido"):
        validate_checkout(checkout)


@linux_only
def test_linux_discovery_alias_priority_multiple_and_renumbering(tmp_path):
    by_id = tmp_path / "serial/by-id"
    by_id.mkdir(parents=True)
    dev = tmp_path / "ttyACM2"
    acm = tmp_path / "ttyACM3"
    usb = tmp_path / "ttyUSB0"
    generic = tmp_path / "ttyACM1"
    for tty in (dev, acm, usb, generic):
        tty.touch()
    alias = by_id / "usb-proxmark.org_proxmark3_iceman__EXAMPLE-if00"
    alias.symlink_to(Path("../..") / dev.name)
    (by_id / "duplicate").symlink_to(dev)
    ports = [
        PortView(str(tty), vid=0x9AC4, pid=0x4B8F, serial_number=f"device-{i}")
        for i, tty in enumerate((dev, acm, usb))
    ]
    # For duplicate aliases, the Proxmark-specific link wins.
    found = serial_devices(ports, tmp_path)
    assert [item.port for item in found] == [str(alias), str(acm), str(usb)]
    assert LinuxBackend.plan_flash(found, None).code == "E102"
    assert LinuxBackend.plan_flash(found, found[2]).port_arg == str(usb)
    new_dev = tmp_path / "ttyACM8"
    dev.rename(new_dev)
    alias.unlink()
    alias.symlink_to(new_dev)
    updated = serial_devices(
        [replace(ports[0], device=str(new_dev)), *ports[1:]], tmp_path
    )
    assert LinuxBackend.reconnect(found[0], updated).port == str(alias)
    assert LinuxBackend.reconnect(found[0], updated[1:]) is None


def test_linux_no_device_and_fallback(tmp_path):
    assert serial_devices([], tmp_path) == []
    assert LinuxBackend.plan_flash([], None).code == "E100"
    for name in ("ttyACM4", "ttyUSB6"):
        tty = tmp_path / name
        tty.touch()
        ports = [PortView(str(tty), vid=0x502D, pid=0x502D)]
        assert [entry.port for entry in serial_devices(ports, tmp_path)] == [str(tty)]
        tty.unlink()


@linux_only
def test_linux_commands_and_errors(checkout, monkeypatch):
    env = replace(make_env(checkout.parent), repo_root=checkout, platform_name="linux")
    config = BuildConfig("PM3GENERIC", "LF_SAMYRUN")
    shell = Mock()
    shell.run.side_effect = [ShellResult(0, "clean", 1), ShellResult(2, "failed", 2)]
    result = LinuxBackend.build(env, shell, config, timeout=60)
    assert result.exit_code == 2 and result.output == "failed"
    assert shell.run.call_args_list[0].args[0] == [
        "make",
        "fullimage/clean",
        "client/clean",
    ]
    args = shell.run.call_args_list[1].args[0]
    assert (
        args[0] == "make"
        and args[1].startswith("-j")
        and args[2:] == ["fullimage", "client"]
    )
    shell.reset_mock()
    shell.run.side_effect = [ShellResult(2, "clean failed", 1)]
    assert LinuxBackend.build(env, shell, config, timeout=60).output == "clean failed"
    assert shell.run.call_count == 1

    monkeypatch.setattr("pm3manager.platform.linux.port_error", lambda port: "")
    client = checkout / "client/proxmark3"
    client.touch(mode=0o755)
    image = checkout / FULLIMAGE_REL
    port = "/dev/serial/by-id/usb-Proxmark3-example"
    shell.run.side_effect = None
    shell.run.return_value = ShellResult(1, "disconnected", 1)
    on_line = Mock()
    assert LinuxBackend.flash(env, shell, port, image, on_line).exit_code == 1
    assert shell.run.call_args.args[0] == [
        str(client),
        "--port",
        port,
        "--flash",
        "--image",
        str(image),
    ]
    assert port in on_line.call_args.args[0]
    monkeypatch.setattr(
        "pm3manager.platform.linux.port_error",
        lambda port: "Sem permissão. Verifique dialout.",
    )
    with pytest.raises(AppError, match="dialout"):
        LinuxBackend.flash(env, shell, port, image, on_line)


@linux_only
def test_linux_process_streams_and_reports_exit(tmp_path):
    env = replace(make_env(tmp_path), platform_name="linux")
    lines = []
    result = NativeExecutor(env, tmp_path).run(
        [
            sys.executable,
            "-c",
            "import sys; print('out'); print('err', file=sys.stderr); sys.exit(7)",
        ],
        timeout=5,
        on_line=lines.append,
    )
    assert result.exit_code == 7
    assert {"out\n", "err\n"} == set(lines)
    assert "".join(lines) == result.output
    with pytest.raises(AppError, match="Não foi possível executar"):
        NativeExecutor(env, tmp_path).run(["/nonexistent/native-command"], timeout=5)


def test_linux_makefile_transaction(checkout, tmp_path):
    config = BuildConfig("PM3GENERIC", "LF_SAMYRUN")
    state = tmp_path / "state"
    target = checkout / "Makefile.platform"
    target.write_text("PLATFORM=PM3RDV4\n")
    session = MakefileSession(
        checkout, state, tmp_path / "backups", config, native=True
    )
    session.__enter__()
    assert "\nSTANDALONE=LF_SAMYRUN\n" in target.read_text()
    assert recover_interrupted(state, native=True)
    assert target.read_text() == "PLATFORM=PM3RDV4\n"


def test_platform_preferences_coexist(tmp_path, monkeypatch):
    monkeypatch.setattr("pm3manager.preferences.data_dir", lambda: tmp_path)
    Preferences(
        proxspace_root="C:/ProxSpace", selected_serial="port:502D:502D:COM7"
    ).save()
    prefs = Preferences.load()
    prefs.linux_checkout = "/home/user/Iceman"
    prefs.linux_serial_port = "/dev/serial/by-id/example"
    prefs.save()
    prefs = Preferences.load()
    assert (prefs.proxspace_root, prefs.selected_serial) == (
        "C:/ProxSpace",
        "port:502D:502D:COM7",
    )
    assert (prefs.linux_checkout, prefs.linux_serial_port) == (
        "/home/user/Iceman",
        "/dev/serial/by-id/example",
    )


@linux_only
def test_linux_gui_selects_serial_and_hides_proxspace(
    qapp, checkout, tmp_path, monkeypatch
):
    from pm3manager.cache.store import FirmwareCache
    from pm3manager.ui.main_window import MainWindow
    from pm3manager.workflow.context import AppContext
    from pm3manager.workflow.lock import OperationLock

    env = replace(
        make_env(tmp_path),
        repo_root=checkout,
        platform_name="linux",
        proxspace_root=None,
        msys_shell=None,
    )
    prefs = Preferences(updates_enabled=False)
    monkeypatch.setattr("pm3manager.preferences.data_dir", lambda: tmp_path)
    monkeypatch.setenv("PM3MANAGER_DATA_DIR", str(tmp_path))
    devices = [
        device(port="/dev/ttyACM0", serial="first"),
        device(port="/dev/ttyUSB0", serial="second"),
    ]
    monkeypatch.setattr("pm3manager.ui.main_window.detect_devices", lambda: devices)
    context = AppContext(
        env,
        prefs,
        [module()],
        NativeExecutor(env, tmp_path),
        FirmwareCache(tmp_path / "cache"),
        OperationLock(),
    )
    window = MainWindow(context)
    try:
        window.show()
        qapp.processEvents()
        assert window.proxspace_button.text() == "Selecionar checkout Iceman"
        assert window.repo_combo.isHidden()
        assert window.updates_panel.prox_summary.isHidden()
        assert window._selected_device() is None
        window.device_combo.setCurrentIndex(2)
        assert window.device_labels["port"].text() == devices[1].port
        assert Preferences.load().linux_serial_port == devices[1].port
        window._poll_devices()
        assert window._selected_device() == devices[1]
        devices.clear()
        window._poll_devices()
        assert window._selected_device() is None
    finally:
        window.close()


@linux_only
def test_native_workflow_authorization_and_flash_result(
    isolated_data, checkout, monkeypatch
):
    from pm3manager.cache.store import FirmwareCache
    from pm3manager.workflow.lock import OperationLock
    from pm3manager.workflow.service import ManagerService

    env = replace(make_env(checkout.parent), repo_root=checkout, platform_name="linux")
    pm3 = device(port="/dev/serial/by-id/usb-Proxmark3-example")
    monkeypatch.setattr("pm3manager.platform.linux.port_error", lambda port: "")
    image = checkout / FULLIMAGE_REL
    fake_build = FakeShell(checkout)
    flash_status = [5, 0]
    build_status = [2, 0]
    client_reply = [ShellResult(0, fake_build.hw_output, 0.1)]

    def run(args, *, timeout, on_line=None):
        if args[0] == "arm-none-eabi-gcc":
            return ShellResult(0, "arm-none-eabi-gcc 13.2.1", 0.1)
        if args[0] == "make" and args[1].startswith("-j"):
            image.parent.mkdir(exist_ok=True)
            image.write_bytes(b"\x7fELF" + bytes(20_000) + env.version.encode())
            (checkout / "client/proxmark3").touch(mode=0o755)
            return ShellResult(
                build_status.pop(0), fake_build._banner().replace("-D", ""), 0.1
            )
        if "--flash" in args:
            return ShellResult(flash_status.pop(0), "All done", 0.1)
        if "-c" in args:
            return client_reply[0]
        return ShellResult(0, "", 0.1)

    service = ManagerService(
        env,
        Preferences(),
        SimpleNamespace(run=run),
        FirmwareCache(isolated_data / "cache"),
        OperationLock(),
        detect=lambda: [pm3],
        port_free=lambda port: (True, ""),
    )
    chosen = module()
    assert service.recompile(chosen).code == "E200"
    assert not image.exists()
    assert not (checkout / "client/proxmark3").exists()
    assert not (checkout / "Makefile.platform").exists()
    assert service.apply(chosen, pm3, force_rebuild=True, flash_authorized=False).ok
    assert flash_status == [5, 0]
    failed = service.apply(chosen, pm3, force_rebuild=False, flash_authorized=True)
    assert not failed.ok and failed.code == "E300"
    checked = service.apply(chosen, pm3, force_rebuild=False, flash_authorized=True)
    assert checked.ok and checked.code == "OK210"
    client_reply[0] = ShellResult(
        1,
        "Capabilities structure version sent by Proxmark3 is not the one expected by this client! (v11 != v13)",
        0.1,
    )
    blocked = service.apply(chosen, pm3, force_rebuild=False, flash_authorized=True)
    assert not blocked.ok and blocked.code == "E107"


def test_linux_cache_fingerprint_ignores_generated_c(checkout):
    previous = source_fingerprint(checkout, ignore_generated=True)
    for file in ("version_pm3.c", "version.c", "fpga_version_info.c"):
        (checkout / "armsrc" / file).write_text("generated")
    assert source_fingerprint(checkout, ignore_generated=True) == previous
    (checkout / "armsrc" / "actual_input.c").write_text("source")
    assert source_fingerprint(checkout, ignore_generated=True) != previous


def test_linux_launch_uses_native_terminal_and_installed_client(checkout, monkeypatch):
    env = replace(make_env(checkout.parent), repo_root=checkout, platform_name="linux")
    port = "/dev/serial/by-id/usb-Proxmark3-example"
    binaries = {
        "proxmark3": "/usr/local/bin/proxmark3",
        "gnome-terminal": "/usr/bin/gnome-terminal",
    }
    launch = Mock()
    monkeypatch.setattr("pm3manager.platform.linux.port_error", lambda port: "")
    monkeypatch.setattr("pm3manager.platform.linux.shutil.which", binaries.get)
    monkeypatch.setattr("pm3manager.platform.linux.subprocess.Popen", launch)
    LinuxBackend.launch(env, port, checkout)
    launch.assert_called_once_with(
        ["/usr/bin/gnome-terminal", "--", "/usr/local/bin/proxmark3", "--port", port],
        cwd=checkout,
        start_new_session=True,
    )


def test_linux_release_uses_the_version_file_compiled_by_make(checkout, monkeypatch):
    (checkout / "armsrc/Makefile").write_text(
        "version_pm3.c: default_version_pm3.c .FORCE\n\t$(Q)$(CP) $< $@\n",
    )
    git = Mock(return_value=SimpleNamespace(stdout="d" * 40 + "\n", returncode=0))
    monkeypatch.setattr("pm3manager.platform.linux.subprocess.run", git)
    env = LinuxBackend.load_environment(Preferences(linux_checkout=str(checkout)))
    assert env.version == "Iceman/master/unknown"
    assert git.call_args.args[0] == ["git", "rev-parse", "HEAD"]
    assert git.call_count == 1


@linux_only
def test_native_lock_prevents_recovery_during_build(tmp_path):
    from pm3manager.workflow.lock import OperationLock

    location = tmp_path / "state" / "operation.lock"
    building = OperationLock(location)
    recovering = OperationLock(location)
    assert building.acquire("build")
    try:
        assert not recovering.acquire("recovery")
    finally:
        building.release()
    assert recovering.acquire("recovery")
    recovering.release()


def test_linux_fingerprint_tracks_local_options_but_not_managed_block(checkout):
    from pm3manager.platform.linux import build_fingerprint

    platform = checkout / "Makefile.platform"
    platform.write_text("PLATFORM=PM3RDV4\nSKIP_LF=1\n")
    first = build_fingerprint(checkout)
    with MakefileSession(
        checkout,
        checkout / "state",
        checkout / "backups",
        BuildConfig("PM3GENERIC", "LF_SAMYRUN"),
        native=True,
    ) as session:
        assert build_fingerprint(checkout) == first
        session.keep()
    platform.write_text(platform.read_text().replace("SKIP_LF=1", "SKIP_LF=0"))
    assert build_fingerprint(checkout) != first


@linux_only
@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("firmware_missing", "E201"),
        ("client_missing", "E302"),
        ("permission", "E106"),
        ("disconnected", "E301"),
        ("renumbered", "OK210"),
        ("protocol", "E107"),
    ],
)
def test_linux_flash_boundaries(isolated_data, checkout, monkeypatch, case, expected):
    from pm3manager.cache.store import FirmwareCache
    from pm3manager.workflow.lock import OperationLock
    from pm3manager.workflow.service import ManagerService

    env = replace(make_env(checkout.parent), repo_root=checkout, platform_name="linux")
    original = device(port="/dev/ttyACM0")
    reappeared = replace(original, port="/dev/ttyACM1")
    detected = [original]
    image = checkout / FULLIMAGE_REL
    if case != "firmware_missing":
        image.parent.mkdir()
        image.write_bytes(b"\x7fELF" + bytes(20_000) + env.version.encode())
    if case != "client_missing":
        (checkout / "client/proxmark3").touch(mode=0o755)
    monkeypatch.setattr("pm3manager.platform.linux.port_error", lambda port: "")
    commands = []
    logs = []

    def run(args, *, timeout, on_line=None):
        commands.append(args)
        if "--flash" in args:
            detected[:] = []
            if on_line:
                on_line("All done\n")
            return ShellResult(0, "All done", 0.1)
        if case == "protocol":
            return ShellResult(
                1,
                "Capabilities structure version sent by Proxmark3 is not the one expected by this client! (v11 != v13)",
                0.1,
            )
        return ShellResult(0, FakeShell(checkout).hw_output, 0.1)

    def wait(_seconds):
        if case == "renumbered":
            detected[:] = [reappeared]

    service = ManagerService(
        env,
        Preferences(),
        SimpleNamespace(run=run),
        FirmwareCache(isolated_data / "cache"),
        OperationLock(),
        detect=lambda: list(detected),
        sleeper=wait,
        port_free=lambda port: (
            (False, "Sem permissão. Verifique dialout.")
            if case == "permission"
            else (True, "")
        ),
    )
    chosen = module()
    if case == "protocol":
        verified = service.verify(original)
        assert (
            verified.code == expected
            and "v11" in verified.technical
            and "v13" in verified.technical
        )
        return
    result = service._guarded(
        "flash", lambda: service._flash(chosen, original, None, logs.append)
    )
    assert result.code == expected
    if case in {"disconnected", "renumbered"}:
        assert "All done\n" in logs
        assert commands[0][-2:] == ["--image", str(image)]
        assert original.port in commands[0]
        if case == "renumbered":
            assert reappeared.port in commands[1]
    else:
        assert not commands
