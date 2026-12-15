import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "launcher"))

from launcher import (  # noqa: E402
    STATE_PROBLEM,
    STATE_RUNNING,
    STATE_STARTING,
    STATE_STOPPED,
    AppletController,
    acquire_instance_lock,
    build_runtime_env,
    release_instance_lock,
)


class _FakeProc:
    def __init__(self, poll_sequence=None):
        self._polls = list(poll_sequence or [None])
        self.terminated = False
        self.killed = False

    def poll(self):
        if len(self._polls) > 1:
            return self._polls.pop(0)
        return self._polls[0]

    def terminate(self):
        self.terminated = True
        self._polls = [0]

    def kill(self):
        self.killed = True
        self._polls = [-9]

    def wait(self, timeout=None):
        return self._polls[-1]


def _make_project_and_config(tmp_path):
    proj = tmp_path / "project"
    proj.mkdir()
    (proj / "app.py").write_text("# dummy", encoding="utf-8")
    cfg = tmp_path / "config.json"
    cfg.write_text(
        json.dumps({"project_dir": str(proj), "python_executable": sys.executable, "port": 5001}),
        encoding="utf-8",
    )
    return proj, cfg


def test_detect_already_running_server(tmp_path):
    _, cfg = _make_project_and_config(tmp_path)
    ctrl = AppletController(
        cfg,
        logger=logging.getLogger("test_launcher"),
        is_responding_fn=lambda port: True,
        is_port_open_fn=lambda host, port: True,
    )
    assert ctrl.detect_initial_state() == STATE_RUNNING
    assert ctrl.external_server is True
    assert ctrl.proc is None


def test_detect_port_busy_shows_problem(tmp_path):
    _, cfg = _make_project_and_config(tmp_path)
    ctrl = AppletController(
        cfg,
        logger=logging.getLogger("test_launcher"),
        is_responding_fn=lambda port: False,
        is_port_open_fn=lambda host, port: True,
    )
    assert ctrl.detect_initial_state() == STATE_PROBLEM
    assert "Port 5001" in ctrl.error_message


def test_state_transitions_and_clean_stop(tmp_path):
    _, cfg = _make_project_and_config(tmp_path)
    seen_states = []
    proc = _FakeProc([None])
    responding = [False]

    def _spawn(pdir, py, port):
        responding[0] = True
        return proc

    ctrl = AppletController(
        cfg,
        logger=logging.getLogger("test_launcher"),
        on_state_change=lambda st, msg: seen_states.append(st),
        is_responding_fn=lambda port: responding[0],
        is_port_open_fn=lambda host, port: False,
        preflight_fn=lambda pdir, py: None,
        spawn_fn=_spawn,
        startup_timeout=2.0,
        poll_interval=0.01,
    )
    assert ctrl.detect_initial_state() == STATE_STOPPED
    assert ctrl.start_server() is True
    assert ctrl.state == STATE_RUNNING
    assert STATE_STARTING in seen_states

    ctrl.stop_server()
    assert proc.terminated is True
    assert ctrl.state == STATE_STOPPED
    assert ctrl.proc is None


def test_crash_auto_restarts_once_then_stops_in_problem(tmp_path):
    _, cfg = _make_project_and_config(tmp_path)
    procs = [_FakeProc([1]), _FakeProc([1])]
    responding = [False]

    def _spawn(pdir, py, port):
        responding[0] = True
        return procs.pop(0)

    ctrl = AppletController(
        cfg,
        logger=logging.getLogger("test_launcher"),
        is_responding_fn=lambda port: responding[0],
        is_port_open_fn=lambda host, port: False,
        preflight_fn=lambda pdir, py: None,
        spawn_fn=_spawn,
        startup_timeout=2.0,
        poll_interval=0.01,
    )
    assert ctrl.start_server() is True
    assert ctrl.state == STATE_RUNNING

    # First crash -> auto-restarts once back to Running
    responding[0] = False
    assert ctrl.poll_health() == STATE_RUNNING
    assert ctrl.auto_restarted_once is True

    # Second crash -> stops in Problem with Restart message
    responding[0] = False
    assert ctrl.poll_health() == STATE_PROBLEM
    assert "Restart" in ctrl.error_message


def test_clean_web_quit_transitions_to_stopped_without_restart(tmp_path):
    _, cfg = _make_project_and_config(tmp_path)
    proc = _FakeProc([0])
    responding = [False]

    def _spawn(pdir, py, port):
        responding[0] = True
        return proc

    ctrl = AppletController(
        cfg,
        logger=logging.getLogger("test_launcher"),
        is_responding_fn=lambda port: responding[0],
        is_port_open_fn=lambda host, port: False,
        preflight_fn=lambda pdir, py: None,
        spawn_fn=_spawn,
        startup_timeout=2.0,
        poll_interval=0.01,
    )
    assert ctrl.start_server() is True
    assert ctrl.poll_health() == STATE_STOPPED
    assert ctrl.auto_restarted_once is False


def test_single_instance_lock(tmp_path):
    lock_path = tmp_path / "applet.lock"
    first = acquire_instance_lock(lock_path)
    assert first is not None
    second = acquire_instance_lock(lock_path)
    assert second is None
    release_instance_lock(first)
    third = acquire_instance_lock(lock_path)
    assert third is not None
    release_instance_lock(third)


def test_build_runtime_env_adds_homebrew_paths_without_duplicates(tmp_path):
    lib1 = tmp_path / "hb_lib"
    lib2 = tmp_path / "usr_lib"
    bin1 = tmp_path / "hb_bin"
    missing = tmp_path / "does_not_exist"
    lib1.mkdir()
    lib2.mkdir()
    bin1.mkdir()

    base = {
        "PATH": f"{bin1}:/usr/bin",
        "DYLD_FALLBACK_LIBRARY_PATH": str(lib1),
    }
    env = build_runtime_env(
        base,
        lib_dirs=(str(lib1), str(lib2), str(missing)),
        bin_dirs=(str(bin1), str(missing)),
    )
    assert env["DYLD_FALLBACK_LIBRARY_PATH"] == f"{lib2}:{lib1}"
    assert env["PATH"] == f"{bin1}:/usr/bin"
    assert str(missing) not in env["DYLD_FALLBACK_LIBRARY_PATH"]
    assert str(missing) not in env["PATH"]
