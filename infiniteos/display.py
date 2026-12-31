"""Nested Wayland/Xwayland fullscreen display session builders."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .config import detect_nested_compositor


@dataclass(frozen=True)
class DisplaySessionPlan:
    """Description of how the guest desktop renders inside an isolated host window."""

    compositor: str
    runtime_dir: Path
    display_env: dict[str, str]
    launch_argv: tuple[str, ...]
    notes: str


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
        return DisplaySessionPlan(
            compositor="Xwayland",
            runtime_dir=runtime_dir,
            display_env={"DISPLAY": display_num, "XAUTHORITY": ""},
            launch_argv=("Xwayland", display_num, "-fullscreen", "-ac", "-noreset"),
            notes="Rootful fullscreen Xwayland window ideal for multi-window XFCE desktops.",
        )

    if picked == "labwc":
        sock_name = f"wayland-infinite-{os_id}"
        return DisplaySessionPlan(
            compositor="labwc",
            runtime_dir=runtime_dir,
            display_env={"WAYLAND_DISPLAY": sock_name},
            launch_argv=("labwc", "-s", sock_name),
            notes="Nested labwc Wayland compositor isolated from host GNOME shell.",
        )

    sock_name = f"wayland-infinite-{os_id}"
    return DisplaySessionPlan(
        compositor=picked,
        runtime_dir=runtime_dir,
        display_env={"WAYLAND_DISPLAY": sock_name},
        launch_argv=(picked,),
        notes=f"Nested {picked} Wayland compositor isolated from host desktop.",
    )
