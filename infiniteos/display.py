"""Nested Wayland/Xwayland fullscreen display session builders."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import detect_nested_compositor


@dataclass(frozen=True)
class DisplaySessionPlan:
    """Description of how the guest desktop renders inside an isolated host window."""

    compositor: str
    runtime_dir: Path
    display_env: dict[str, str]
    launch_argv: tuple[str, ...]
    notes: str
    socket_path: Path | None = None


@dataclass(frozen=True)
class SessionOutcome:
    """Result returned when either the display window or guest session ends."""

    ended_by: str  # "display" | "guest" | "error"
    display_returncode: int | None
    guest_returncode: int | None
    error: str | None = None


def get_x11_socket_path(display_num: str) -> Path:
    """Return the Unix domain socket path for an X11 display like ':42'."""
    clean = display_num.lstrip(":").split(".", 1)[0]
    return Path(f"/tmp/.X11-unix/X{clean}")


def detect_nested_x11_geometry(host_display: str | None = None) -> tuple[int, int]:
    """Pick a crisp logical WxH for rootful Xwayland instead of its 640x480 default."""
    target = host_display or os.environ.get("DISPLAY") or ":0"
    if shutil.which("xrandr") is not None:
        try:
            proc = subprocess.run(
                ["xrandr", "--query"],
                env={**os.environ, "DISPLAY": target},
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0:
                match = re.search(r"connected primary (\d+)x(\d+)\+", proc.stdout)
                if match is None:
                    match = re.search(r"connected (\d+)x(\d+)\+", proc.stdout)
                if match is not None:
                    width, height = int(match.group(1)), int(match.group(2))
                    # On high-DPI laptop panels (e.g. 2880x1800 OLED), target a comfortable
                    # 1920-wide logical resolution so DPI=96 apps are neither tiny nor blurry.
                    if width >= 2560 and height > 0:
                        scaled_h = round(height * (1920 / width))
                        return 1920, max(1080, scaled_h - (scaled_h % 2))
                    if width >= 1024 and height >= 600:
                        return width, height
        except (OSError, subprocess.TimeoutExpired):
            pass
    return 1920, 1200


def build_guest_session_shell_command(
    display_env: dict[str, str],
    desktop_profile: str = "xfce",
) -> str:
    """Build the shell command run as the non-root user inside the guest container."""
    exports = [f"{key}={shlex.quote(val)}" for key, val in display_env.items()]
    if "DISPLAY" in display_env:
        exports.append("XDG_SESSION_TYPE=x11")
    elif "WAYLAND_DISPLAY" in display_env:
        exports.append("XDG_SESSION_TYPE=wayland")
    export_line = "export " + " ".join(exports)
    session_bin = "startplasma-x11" if desktop_profile == "plasma" and "DISPLAY" in display_env else "startxfce4"
    return (
        f"{export_line}; "
        f'mkdir -p "/tmp/runtime-$(id -u)" && chmod 0700 "/tmp/runtime-$(id -u)"; '
        f'export XDG_RUNTIME_DIR="/tmp/runtime-$(id -u)"; '
        f"exec dbus-run-session {session_bin}"
    )


def wait_for_socket(socket_path: Path, timeout_s: float = 8.0, poll_s: float = 0.1) -> bool:
    """Wait until a nested display Unix socket appears on disk."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if socket_path.exists():
            return True
        time.sleep(poll_s)
    return socket_path.exists()


def _terminate_proc(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)
    if proc.stderr is not None:
        proc.stderr.close()


def supervise_display_and_guest(
    display_argv: tuple[str, ...],
    guest_argv: list[str],
    *,
    socket_path: Path | None = None,
    before_guest_start: Callable[[], None] | None = None,
    poll_s: float = 0.25,
) -> SessionOutcome:
    """Run the nested display server and guest desktop together until either exits.

    Closing the host fullscreen window stops the guest desktop session, and clicking
    Log Out / Back to Ubuntu inside the guest closes the fullscreen display window.
    """
    display_proc = subprocess.Popen(
        list(display_argv),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    guest_proc: subprocess.Popen[str] | None = None
    try:
        if socket_path is not None and not wait_for_socket(socket_path, timeout_s=8.0):
            err = ""
            if display_proc.poll() is not None and display_proc.stderr is not None:
                err = display_proc.stderr.read().strip()
            return SessionOutcome(
                ended_by="error",
                display_returncode=display_proc.poll(),
                guest_returncode=None,
                error=err or f"Display socket did not appear at {socket_path}",
            )

        if before_guest_start is not None:
            before_guest_start()

        guest_proc = subprocess.Popen(
            guest_argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )

        while True:
            d_rc = display_proc.poll()
            g_rc = guest_proc.poll()
            if d_rc is not None:
                _terminate_proc(guest_proc)
                return SessionOutcome(
                    ended_by="display",
                    display_returncode=d_rc,
                    guest_returncode=guest_proc.poll(),
                )
            if g_rc is not None:
                err = None
                if g_rc != 0 and guest_proc.stderr is not None:
                    err = guest_proc.stderr.read().strip() or f"Guest exited with code {g_rc}"
                _terminate_proc(display_proc)
                return SessionOutcome(
                    ended_by="error" if err else "guest",
                    display_returncode=display_proc.poll(),
                    guest_returncode=g_rc,
                    error=err,
                )
            time.sleep(poll_s)
    finally:
        if guest_proc is not None:
            _terminate_proc(guest_proc)
        _terminate_proc(display_proc)


def build_nested_display_plan(
    os_id: str,
    desktop_profile: str = "xfce",
    compositor: str | None = None,
) -> DisplaySessionPlan:
    """Create a nested fullscreen display plan using labwc, sway, or rootful Xwayland.

    Avoids binding the host GNOME compositor socket directly and uses a dedicated
    nested socket so guest crashes cannot take down the host desktop.
    """
    picked = compositor or detect_nested_compositor() or "Xwayland"
    uid = os.getuid()
    runtime_dir = Path(f"/run/user/{uid}/infiniteos-{os_id}")

    if picked == "Xwayland" or desktop_profile == "xfce":
        display_num = ":42"
        width, height = detect_nested_x11_geometry()
        return DisplaySessionPlan(
            compositor="Xwayland",
            runtime_dir=runtime_dir,
            display_env={"DISPLAY": display_num, "XAUTHORITY": ""},
            launch_argv=(
                "Xwayland",
                display_num,
                "-geometry",
                f"{width}x{height}",
                "-dpi",
                "96",
                "-fullscreen",
                "-ac",
            ),
            notes=f"Rootful fullscreen Xwayland ({width}x{height}, DPI 96) for multi-window desktops.",
            socket_path=get_x11_socket_path(display_num),
        )

    if picked == "labwc":
        sock_name = f"wayland-infinite-{os_id}"
        return DisplaySessionPlan(
            compositor="labwc",
            runtime_dir=runtime_dir,
            display_env={"WAYLAND_DISPLAY": sock_name},
            launch_argv=("labwc", "-s", sock_name),
            notes="Nested labwc Wayland compositor isolated from host GNOME shell.",
            socket_path=runtime_dir / sock_name,
        )

    sock_name = f"wayland-infinite-{os_id}"
    return DisplaySessionPlan(
        compositor=picked,
        runtime_dir=runtime_dir,
        display_env={"WAYLAND_DISPLAY": sock_name},
        launch_argv=(picked,),
        notes=f"Nested {picked} Wayland compositor isolated from host desktop.",
        socket_path=runtime_dir / sock_name,
    )
