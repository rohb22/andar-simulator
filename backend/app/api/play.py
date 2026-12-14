"""Open the SUMO GUI for one stored period plan (local desktop app only).

The installed ANDAR app runs on the operator's own Windows desktop, so it can
show the actual SUMO simulation in a window. The cloud deployment has no display
and therefore never exposes this endpoint in its UI.

The plan comes from the latest optimize result; the flow and vtypes files are
the ones the optimizer wrote for that period, so the GUI shows the same demand
the analysis used. Only the best plan's traffic-light program is regenerated.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi import APIRouter

from app import config as cfg
from app import db
from app.api.jobs import CODE_PRECONDITION
from app.api.projects import (
    CODE_SUMO_FAILED,
    _db_path,
    _net_path,
    _project_dir,
)
from app.api.results import _payload, _result_rows
from app.models.errors import CODE_NOT_FOUND, error_response
from app.optimize.optimizer import effective_junction_id
from app.optimize.tls import enforcer_net, junction_type, write_program_additional
from app.optimize.webster import TimingPhase, TimingPlan
from app.sim.binaries import find_binary
from app.sim.network import load_net

router = APIRouter()

_MESSAGE_NO_PLAN = (
    "there is no stored plan for this period — run the analysis first"
)
_MESSAGE_NO_WORKDIR = (
    "the simulation files for this period are no longer on disk — run the "
    "analysis again"
)
_MESSAGE_NO_GUI = (
    "SUMO GUI is not available in this installation. The graph is present in "
    "the desktop package; use the browser version only for analysis."
)


def _latest_plan(project_id: str, period_id: str) -> dict | None:
    """The plan dict of the latest optimize result that includes this period."""
    for row in _result_rows(project_id):
        if row["kind"] != "optimize":
            continue
        payload = _payload(row)
        for plan in payload.get("periods") or []:
            if str(plan.get("period_id")) == period_id:
                return plan
    return None


def _timing_plan(plan: dict) -> TimingPlan:
    """Rebuild the dataclass the TLS writer consumes from the API plan dict."""
    return TimingPlan(
        cycle_s=int(plan["cycle_s"]),
        cycle_source=str(plan["cycle_source"]),
        yellow_s=float(plan["yellow_s"]),
        all_red_s=float(plan["all_red_s"]),
        phases=[
            TimingPhase(
                name=str(phase["name"]),
                green_s=int(phase["green_s"]),
                left_turns=str(phase.get("left_turns", "permitted")),
                movements=[
                    [str(edge) for edge in movement]
                    for movement in phase.get("movements", [])
                ],
            )
            for phase in plan["phases"]
        ],
        min_green_s=int(plan["min_green_s"]),
        max_cycle_s=int(plan["max_cycle_s"]),
    )


@router.post(
    "/projects/{project_id}/periods/{period_id}/play",
    tags=["results"],
)
def play_period(project_id: str, period_id: str):
    """Launch the SUMO GUI for the latest analysis of one period."""
    if db.get_project(project_id, _db_path()) is None:
        return error_response(
            404, CODE_NOT_FOUND, f"no project has the id {project_id!r}"
        )

    plan = _latest_plan(project_id, period_id)
    if plan is None:
        return error_response(404, CODE_NOT_FOUND, _MESSAGE_NO_PLAN)

    net_path = Path(_net_path(project_id))
    workdir = net_path.parent / "optimize" / str(plan["period_id"])
    flows = workdir / "flows.rou.xml"
    vtypes = workdir / "vtypes.add.xml"
    if not flows.is_file() or not vtypes.is_file():
        return error_response(409, CODE_PRECONDITION, _MESSAGE_NO_WORKDIR)

    try:
        sumo_gui = find_binary("sumo-gui")
    except RuntimeError:
        return error_response(409, CODE_PRECONDITION, _MESSAGE_NO_GUI)

    project_dir = Path(_project_dir(project_id))
    plain_prefix = project_dir / "net" / "plain" / "base"
    play_dir = workdir / "play"
    project = db.get_project(project_id, _db_path())
    junction_id = effective_junction_id(project, load_net(net_path))
    if junction_id == "":
        return error_response(409, CODE_PRECONDITION, _MESSAGE_NO_PLAN)

    try:
        if junction_type(net_path, junction_id) == "traffic_light":
            gui_net = net_path
        else:
            gui_net = Path(
                enforcer_net(net_path, plain_prefix, junction_id, play_dir)["net_path"]
            )
        program = write_program_additional(
            gui_net,
            junction_id,
            _timing_plan(plan["plan"]),
            play_dir / "program.add.xml",
        )
    except Exception as exc:  # noqa: BLE001 - report the real SUMO exception
        return error_response(500, CODE_SUMO_FAILED, str(exc))

    command = [
        sumo_gui,
        "--net-file",
        str(gui_net),
        "--route-files",
        str(flows),
        "--additional-files",
        f"{vtypes},{program.path}",
        "--begin",
        "0",
        "--end",
        str(cfg.WARMUP_S + cfg.EVAL_S),
        "--seed",
        str(cfg.SEEDS[0]),
        "--start",
        "--delay",
        "50",
    ]
    try:
        subprocess.Popen(command, cwd=str(workdir))
    except OSError as exc:
        return error_response(500, CODE_SUMO_FAILED, str(exc))

    return {
        "status": "launched",
        "period_id": plan["period_id"],
        "message": "SUMO simulation opened in a new window.",
    }
