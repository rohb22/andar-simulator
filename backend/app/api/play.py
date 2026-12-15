"""Simulation playback for one stored period plan.

Two local-app paths share the same prepared scenario:

* ``play`` opens the normal SUMO GUI window;
* ``animation`` records a short FCD clip (first three minutes after warm-up)
  and returns a compact JSON the React app plays inside its own canvas.

The cloud deployment can serve the JSON clip too; it never opens a GUI. The
plan comes from the latest optimize result, and the flows/vtypes are the ones
the optimizer wrote for that period, so playback shows the same demand the
analysis used.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

import sumolib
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
from app.sim.binaries import NO_WINDOW, find_binary
from app.sim.network import load_net

router = APIRouter()

_MESSAGE_NO_PLAN = "there is no stored plan for this period — run the analysis first"
_MESSAGE_NO_WORKDIR = (
    "the simulation files for this period are no longer on disk — run the "
    "analysis again"
)
_MESSAGE_NO_GUI = (
    "SUMO GUI is not available in this installation. Use the in-app animation "
    "instead."
)

# How much of the run the embedded player records after warm-up. Three minutes
# is enough to show one or two full rotations without making a huge JSON file.
ANIMATION_SECONDS = 180
ANIMATION_SAMPLE_S = 2
ANIMATION_JSON = "animation.json"
# Show the crossing, not the whole imported approach roads: a 120 m square keeps
# vehicles large enough to read while still showing traffic entering.
ANIMATION_RADIUS_M = 80.0

# Vehicle colours are a frontend concern; the payload only names the type ids.
# SUMO's native "real world" scheme draws vehicles as recognisable cars/buses/
# trucks instead of the sparse default styling.
GUI_SETTINGS_XML = (
    '<viewsettings>\n'
    '    <scheme name="real world"/>\n'
    '    <delay value="50"/>\n'
    '</viewsettings>\n'
)


def write_gui_settings(play_dir: Path) -> Path:
    """Write the real-world view settings the native SUMO window opens with."""
    play_dir.mkdir(parents=True, exist_ok=True)
    path = play_dir / "gui-settings.xml"
    path.write_text(GUI_SETTINGS_XML, encoding="utf-8")
    return path


class PlayError(Exception):
    """A plain, user-facing reason playback cannot start."""

    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class Prepared:
    """The files one period's playback loads."""

    plan: dict
    workdir: Path
    gui_net: Path
    flows: Path
    vtypes: Path
    program: Path
    junction_id: str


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


def _prepare(project_id: str, period_id: str) -> Prepared:
    """Resolve the stored plan and write its program for playback."""
    project = db.get_project(project_id, _db_path())
    if project is None:
        raise PlayError(404, CODE_NOT_FOUND, f"no project has the id {project_id!r}")

    plan = _latest_plan(project_id, period_id)
    if plan is None:
        raise PlayError(404, CODE_NOT_FOUND, _MESSAGE_NO_PLAN)

    net_path = Path(_net_path(project_id))
    workdir = net_path.parent / "optimize" / str(plan["period_id"])
    flows = workdir / "flows.rou.xml"
    vtypes = workdir / "vtypes.add.xml"
    if not flows.is_file() or not vtypes.is_file():
        raise PlayError(409, CODE_PRECONDITION, _MESSAGE_NO_WORKDIR)

    project_dir = Path(_project_dir(project_id))
    plain_prefix = project_dir / "net" / "plain" / "base"
    play_dir = workdir / "play"
    junction_id = effective_junction_id(project, load_net(net_path))
    if junction_id == "":
        raise PlayError(409, CODE_PRECONDITION, _MESSAGE_NO_PLAN)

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
        raise PlayError(500, CODE_SUMO_FAILED, str(exc)) from exc

    return Prepared(
        plan=plan,
        workdir=workdir,
        gui_net=gui_net,
        flows=flows,
        vtypes=vtypes,
        program=program.path,
        junction_id=junction_id,
    )


def _animation_payload(prepared: Prepared) -> dict:
    """Record and parse the short FCD clip; cache it by the scenario bytes."""
    cache_dir = prepared.workdir / "play"
    cache_dir.mkdir(parents=True, exist_ok=True)
    signature = hashlib.sha256(
        prepared.flows.read_bytes()
        + prepared.program.read_bytes()
        + (
            f"{cfg.WARMUP_S}:{cfg.EVAL_S}:{ANIMATION_SECONDS}:"
            f"{ANIMATION_SAMPLE_S}:{ANIMATION_RADIUS_M}"
        ).encode()
    ).hexdigest()[:16]
    cache_path = cache_dir / f"{ANIMATION_JSON}.{signature}.json"
    if cache_path.is_file():
        return json.loads(cache_path.read_text(encoding="utf-8"))

    try:
        sumo = find_binary("sumo")
    except RuntimeError as exc:
        raise PlayError(409, CODE_PRECONDITION, str(exc)) from exc

    fcd_path = cache_dir / f"fcd.{signature}.xml"
    end_s = int(cfg.WARMUP_S) + ANIMATION_SECONDS
    command = [
        sumo,
        "--net-file",
        str(prepared.gui_net),
        "--route-files",
        str(prepared.flows),
        "--additional-files",
        f"{prepared.vtypes},{prepared.program}",
        "--begin",
        "0",
        "--end",
        str(end_s),
        "--seed",
        str(cfg.SEEDS[0]),
        "--fcd-output",
        str(fcd_path),
        "--device.fcd.period",
        str(ANIMATION_SAMPLE_S),
        "--no-step-log",
    ]
    result = subprocess.run(
        command,
        cwd=str(prepared.workdir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        creationflags=NO_WINDOW,
    )
    if result.returncode != 0:
        raise PlayError(
            500,
            CODE_SUMO_FAILED,
            (result.stderr[-2000:].strip() or "sumo failed while recording the animation"),
        )

    payload = _parse_fcd(
        fcd_path,
        prepared.gui_net,
        prepared.plan,
        end_s,
        prepared.junction_id,
    )
    cache_path.write_text(
        json.dumps(payload, separators=(",", ":")), encoding="utf-8"
    )
    fcd_path.unlink(missing_ok=True)
    return payload


def _parse_fcd(
    fcd_path: Path,
    net_path: Path,
    plan: dict,
    end_s: int,
    junction_id: str,
) -> dict:
    """Turn SUMO's projected FCD XML into compact canvas frames."""
    net = sumolib.net.readNet(str(net_path), withInternal=False)
    edges = []
    for edge in net.getEdges():
        shape = [(round(x, 1), round(y, 1)) for x, y in edge.getShape()]
        if len(shape) < 2:
            continue
        edges.append({"id": edge.getID(), "points": [list(point) for point in shape]})

    node = net.getNode(junction_id)
    if node is not None:
        centre_x, centre_y = node.getCoord()
        min_x = centre_x - ANIMATION_RADIUS_M
        max_x = centre_x + ANIMATION_RADIUS_M
        min_y = centre_y - ANIMATION_RADIUS_M
        max_y = centre_y + ANIMATION_RADIUS_M
    else:
        xs = [x for edge in edges for x, _y in edge["points"]]
        ys = [y for edge in edges for _x, y in edge["points"]]
        min_x, max_x = min(xs, default=0.0), max(xs, default=1.0)
        min_y, max_y = min(ys, default=0.0), max(ys, default=1.0)

    root = ElementTree.parse(fcd_path).getroot()
    type_index: dict[str, int] = {}
    frames: list[dict] = []
    start_s = int(cfg.WARMUP_S)
    for timestep in root.findall("timestep"):
        time_s = float(timestep.get("time", "0"))
        if time_s < start_s:
            continue
        vehicles: list[list[float | int]] = []
        for vehicle in timestep.findall("vehicle"):
            type_id = vehicle.get("type") or "vehicle"
            index = type_index.setdefault(type_id, len(type_index))
            x = round(float(vehicle.get("x", "0")), 1)
            y = round(float(vehicle.get("y", "0")), 1)
            angle = round(float(vehicle.get("angle", "0")), 1)
            vehicles.append([x, y, angle, index])
        frames.append({"t": round(time_s - start_s, 1), "vehicles": vehicles})

    return {
        "period_id": plan["period_id"],
        "period_label": plan["period_label"],
        "window": plan["window"],
        "duration_s": max(0, end_s - start_s),
        "sample_s": ANIMATION_SAMPLE_S,
        "bounds": {
            "minX": min_x,
            "minY": min_y,
            "maxX": max_x,
            "maxY": max_y,
        },
        "types": list(type_index),
        "edges": edges,
        "frames": frames,
    }


@router.post("/projects/{project_id}/periods/{period_id}/animation", tags=["results"])
def animation_period(project_id: str, period_id: str):
    """Return a compact recorded simulation clip for the in-app player."""
    try:
        prepared = _prepare(project_id, period_id)
        return _animation_payload(prepared)
    except PlayError as exc:
        return error_response(exc.status, exc.code, exc.message)


@router.post("/projects/{project_id}/periods/{period_id}/play", tags=["results"])
def play_period(project_id: str, period_id: str):
    """Launch the SUMO GUI for the latest analysis of one period."""
    try:
        prepared = _prepare(project_id, period_id)
    except PlayError as exc:
        return error_response(exc.status, exc.code, exc.message)

    try:
        sumo_gui = find_binary("sumo-gui")
    except RuntimeError:
        return error_response(409, CODE_PRECONDITION, _MESSAGE_NO_GUI)

    gui_settings = write_gui_settings(prepared.workdir / "play")
    command = [
        sumo_gui,
        "--net-file",
        str(prepared.gui_net),
        "--route-files",
        str(prepared.flows),
        "--additional-files",
        f"{prepared.vtypes},{prepared.program}",
        "--gui-settings-file",
        str(gui_settings),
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
        subprocess.Popen(command, cwd=str(prepared.workdir))
    except OSError as exc:
        return error_response(500, CODE_SUMO_FAILED, str(exc))

    return {
        "status": "launched",
        "period_id": prepared.plan["period_id"],
        "message": "SUMO simulation opened in a new window.",
    }
