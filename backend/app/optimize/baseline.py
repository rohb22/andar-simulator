"""Before/baseline and candidate simulation scenarios (Task 2.9).

The optimizer (Task 2.13) compares a *before* run with *candidate* runs, so it
needs one small, explicit description of what each run loads: a network plus the
additional files SUMO must load on top of it. `Scenario` is that description;
`app.sim.run` consumes its two paths directly (`--net-file`, `--additional-files`).

"Before" means different things per junction type, and the difference is the
whole point of the comparison (AGENTS §9):

* **Signalized junction:** the net **as imported**, with its existing signal
  program. No additional file is written, so nothing overrides the program the
  junction actually has — that is the existing timing the plan must beat.
* **Priority / unregulated junction:** the net as-is, with no traffic light at
  all. That is the honest "before" for an intersection an enforcer currently
  directs by hand; inventing a default signal program here would flatter the
  candidate.

Candidates always apply the same K-phase `TimingPlan` (addendum P.2/P.4: one
single-approach phase per green, with the stored plan's movements):

* **Signalized junction:** `write_program_additional` overrides the imported
  program in the same net — the base network is never rebuilt.
* **Unsignalized junction:** `enforcer_net` (Task 2.8) first rebuilds a
  `traffic_light` variant of the junction in the workdir, then the program is
  written for that variant. This is how an enforcer plan is simulated; the
  enforcer label keeps the result readable as "this is a converted network, not
  what exists today".

Both scenario builders are pure with respect to the base network: `before`
returns the net unchanged, and `candidate` only writes into `workdir` (for the
signalized branch the net stays untouched and only the additional file is new).
"""

from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

from app import config as cfg
from app.optimize.tls import (
    enforcer_net,
    junction_type,
    read_tls_meta,
    set_junction_type,
    write_program_additional,
)
from app.optimize.webster import TimingPhase, TimingPlan

# Scenario labels, read by the evaluator (Task 2.10) and plan text (Task 2.14).
BEFORE_LABEL = "before"
CANDIDATE_LABEL = "candidate"
ENFORCER_LABEL = "enforcer"

# The one junction type that already carries a signal program. Everything else
# (`priority`, `unregulated`, …) has none and needs the enforcer variant.
SIGNALIZED_TYPE = "traffic_light"

# What the candidate is compared with (the explicit "Compared with:" line). The
# default is the honest question at a PH junction: "does a plan beat having no
# control at all?", regardless of what the map happens to say the junction is.
BASELINE_UNREGULATED = "unregulated"
BASELINE_IMPORTED = "imported"
BASELINE_ENTERED = "entered"
BASELINE_MODES = (BASELINE_UNREGULATED, BASELINE_IMPORTED, BASELINE_ENTERED)
DEFAULT_BASELINE_MODE = BASELINE_UNREGULATED

# Sanity range for one entered green (seconds). A zero-second green serves
# nothing and a 120 s single-approach hold is already far beyond any real PH
# arrangement, so both ends are refused rather than simulated.
ENTERED_GREEN_MIN_S = 1
ENTERED_GREEN_MAX_S = 120


@dataclass(frozen=True)
class Baseline:
    """What the recommended plan is measured against.

    ``mode`` is one of `BASELINE_MODES`; ``greens`` is only meaningful for
    ``"entered"`` and lists the operator's current green per derived phase, in
    the phase plan's own order.
    """

    mode: str = DEFAULT_BASELINE_MODE
    greens: tuple[int, ...] = ()


@dataclass(frozen=True)
class BaselineInfo:
    """The baseline as reported with a period result and the plan text.

    ``description`` is finished product copy ("unregulated junction (no signal
    or officer)"); ``cycle_s`` is the compared programme's cycle when it has
    one (imported signal, entered plan) or ``None``; ``phases`` lists the
    entered greens by phase name (empty for the other modes, which have no
    per-phase greens the tool chose).
    """

    mode: str
    description: str
    cycle_s: int | None
    phases: tuple[tuple[str, int], ...] = ()

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "description": self.description,
            "cycle_s": self.cycle_s,
            "phases": [
                {"name": name, "green_s": green} for name, green in self.phases
            ],
        }


@dataclass
class Scenario:
    """Everything one simulation run loads besides demand.

    ``net_path`` is the `.net.xml`; ``additional_paths`` holds the extra XML
    files SUMO loads on top of it (usually just the program override written
    from a `TimingPlan`); ``label`` says which side of the comparison this is.
    """

    net_path: Path
    additional_paths: list[Path]
    label: str


def before_scenario(net_path, junction_id: str) -> Scenario:
    """Describe the "before" run: the network exactly as imported.

    A signalized junction keeps its existing program (no additional file, so no
    override); an unsignalized junction runs with no traffic light. Both cases
    are the same call because neither writes anything — the branch that matters
    is in `candidate_scenario`.

    Raises `ValueError` when the junction is not in the network (via
    `junction_type`), so a typo cannot silently produce an empty scenario.
    """
    net_path = Path(net_path)
    junction_type(net_path, junction_id)  # validates the junction exists
    return Scenario(net_path=net_path, additional_paths=[], label=BEFORE_LABEL)


def candidate_scenario(
    net_path,
    plain_prefix,
    junction_id: str,
    plan,
    workdir,
) -> Scenario:
    """Describe a candidate run that applies `plan` to the junction.

    Signalized junction: the net as imported, plus the program override written
    by `write_program_additional` (label ``"candidate"``).

    Unsignalized junction: the `traffic_light` variant rebuilt by `enforcer_net`
    in `workdir`, plus the program override written for that variant (label
    ``"enforcer"``).

    `workdir` receives the variant net (unsignalized branch only) and the
    additional file in both branches. It is created when needed, and the base
    network at `net_path` is never modified.
    """
    net_path = Path(net_path)
    workdir = Path(workdir)

    if junction_type(net_path, junction_id) == SIGNALIZED_TYPE:
        scenario_net = net_path
        label = CANDIDATE_LABEL
    else:
        scenario_net = Path(
            enforcer_net(net_path, plain_prefix, junction_id, workdir)["net_path"]
        )
        label = ENFORCER_LABEL

    additional = write_program_additional(
        scenario_net, junction_id, plan, workdir / f"{label}_program.add.xml"
    )
    # `additional.warnings` reports movements no phase serves. The optimizer
    # attaches the stored/default phase plan's movements (addendum Task P.4), so
    # a run it drives greens every phase; any other caller that passes a plan
    # without movements gets an all-red program and that warning. `Scenario` has
    # no warnings field yet, so the note is not reinterpreted here.
    return Scenario(
        net_path=scenario_net,
        additional_paths=[additional.path],
        label=label,
    )


# --------------------------------------------------------------------------
# Explicit comparison baseline ("Compared with: …")
# --------------------------------------------------------------------------


def baseline_from_request(mode: str | None = None, greens=None) -> Baseline:
    """Validate a request's baseline object before anything is simulated.

    A missing mode is the default (`"unregulated"`), so a caller that has no
    opinion still gets an explicit, named comparison. Greens are only used by
    ``"entered"`` and must be given then; every other combination is refused
    with a plain `ValueError` (the API turns it into `400 VALIDATION`), never
    silently dropped.
    """
    mode = DEFAULT_BASELINE_MODE if mode is None else str(mode).strip()
    if mode not in BASELINE_MODES:
        raise ValueError(
            f"unknown baseline mode {mode!r}; expected one of "
            + ", ".join(BASELINE_MODES)
        )

    values = tuple(int(green) for green in (greens or ()))
    if mode != BASELINE_ENTERED and values:
        raise ValueError(
            f"baseline greens are only used with mode {BASELINE_ENTERED!r}; "
            f"mode {mode!r} takes no greens"
        )
    if mode == BASELINE_ENTERED and not values:
        raise ValueError(
            "baseline mode 'entered' needs one green duration per phase, "
            "in the phase plan's order — none were given"
        )
    return Baseline(mode=mode, greens=values)


def check_entered_greens(baseline: Baseline, phase_count: int) -> None:
    """Refuse an entered plan that cannot be laid over the derived phases.

    One green per phase, in the phase plan's order; each 1..120 s. This is a
    user-input rule, so it raises a plain message naming the phase, never a
    silent pad or clamp.
    """
    if baseline.mode != BASELINE_ENTERED:
        return
    if len(baseline.greens) != phase_count:
        noun = "duration" if phase_count == 1 else "durations"
        raise ValueError(
            f"baseline mode 'entered' needs {phase_count} green {noun} "
            f"(one per phase), got {len(baseline.greens)}"
        )
    for index, green in enumerate(baseline.greens, start=1):
        if not ENTERED_GREEN_MIN_S <= green <= ENTERED_GREEN_MAX_S:
            raise ValueError(
                f"entered green for phase {index} is {green} s — each green "
                f"must be {ENTERED_GREEN_MIN_S}-{ENTERED_GREEN_MAX_S} s"
            )


def imported_program_summary(net_path, junction_id: str):
    """``(cycle_s, phase_count)`` of the signal program in the net, or None.

    Used only for the imported baseline's description. The program is the one
    `read_tls_meta` reports as active for this junction; a junction without one
    (priority/unregulated) has no summary and says so in its own description.
    """
    net_path = Path(net_path)
    meta = read_tls_meta(net_path, junction_id)
    if meta["tl_id"] is None:
        return None
    root = ElementTree.parse(net_path).getroot()
    for logic in root.findall("tlLogic"):
        if logic.get("id") != meta["tl_id"]:
            continue
        if logic.get("programID") != meta["program_id"]:
            continue
        durations = [
            float(phase.get("duration", 0) or 0) for phase in logic.findall("phase")
        ]
        if not durations:
            return None
        return int(round(sum(durations))), len(durations)
    return None


def baseline_scenario(
    net_path,
    plain_prefix,
    junction_id: str,
    baseline: Baseline,
    phase_plan,
    workdir,
) -> tuple[Scenario, BaselineInfo]:
    """Describe and prepare the run the candidate is compared with.

    * ``"unregulated"`` (default) — no active control. A priority/unregulated
      net is used as-is; a ``traffic_light`` junction is rebuilt as ``priority``
      in `workdir` first (the existing `set_junction_type`), so a mapped signal
      is still compared with "no signal or officer".
    * ``"imported"`` — the net exactly as imported (a signalized junction keeps
      its own program).
    * ``"entered"`` — the operator's current greens over the derived phase plan,
      written as a fresh TLS program (`write_program_additional`); the cycle is
      the greens plus one clearance per change.

    Returns ``(Scenario, BaselineInfo)``. Only the entered mode writes an
    additional program; the rebuilt variants live under `workdir` and the base
    network is never modified.
    """
    net_path = Path(net_path)
    workdir = Path(workdir)
    mode = baseline.mode
    if mode not in BASELINE_MODES:
        raise ValueError(
            f"unknown baseline mode {mode!r}; expected one of "
            + ", ".join(BASELINE_MODES)
        )
    current_type = junction_type(net_path, junction_id)

    if mode == BASELINE_IMPORTED:
        scenario = Scenario(
            net_path=net_path, additional_paths=[], label=BEFORE_LABEL
        )
        if current_type == SIGNALIZED_TYPE:
            summary = imported_program_summary(net_path, junction_id)
            cycle_s = summary[0] if summary is not None else None
            phase_count = summary[1] if summary is not None else 0
            description = (
                f"signal program imported with the map (cycle {cycle_s} s, "
                f"{phase_count} phase(s))"
            )
        else:
            cycle_s = None
            # SUMO calls this a "priority" junction, but the operator's word
            # for it is simply "no signal or officer". Never show the internal
            # type name in product copy.
            description = "junction as imported with the map (no signal or officer)"
        return scenario, BaselineInfo(
            mode=mode, description=description, cycle_s=cycle_s
        )

    if mode == BASELINE_UNREGULATED:
        if current_type == SIGNALIZED_TYPE:
            variant = Path(
                set_junction_type(
                    plain_prefix, junction_id, "priority", workdir / "unregulated"
                )
            )
        else:
            variant = net_path
        return (
            Scenario(net_path=variant, additional_paths=[], label=BEFORE_LABEL),
            BaselineInfo(
                mode=mode,
                description="unregulated junction (no signal or officer)",
                cycle_s=None,
            ),
        )

    # mode == "entered": the operator's current plan as a signal programme.
    check_entered_greens(baseline, len(phase_plan.phases))
    if current_type == SIGNALIZED_TYPE:
        scenario_net = net_path
    else:
        scenario_net = Path(
            set_junction_type(
                plain_prefix, junction_id, "traffic_light", workdir / "entered"
            )
        )

    plan = entered_plan(phase_plan, baseline.greens)
    additional = write_program_additional(
        scenario_net,
        junction_id,
        plan,
        workdir / "entered_program.add.xml",
    )
    names = ", ".join(
        f"{phase.name} {green} s"
        for phase, green in zip(phase_plan.phases, baseline.greens)
    )
    return (
        Scenario(
            net_path=scenario_net,
            additional_paths=[additional.path],
            label=BEFORE_LABEL,
        ),
        BaselineInfo(
            mode=mode,
            description=(
                f"your entered current plan (cycle {plan.cycle_s} s — {names})"
            ),
            cycle_s=plan.cycle_s,
            phases=tuple(
                (phase.name, green)
                for phase, green in zip(phase_plan.phases, baseline.greens)
            ),
        ),
    )


def entered_plan(phase_plan, greens) -> TimingPlan:
    """The operator's greens as a `TimingPlan` aligned with the derived phases.

    Order and movements come from the phase plan (so the writer greens exactly
    the stored movements); the cycle is the greens plus one yellow + all-red per
    change. ``cycle_source="operator"`` states who chose the timing.
    """
    clearance_each = cfg.YELLOW_S + cfg.ALL_RED_S
    return TimingPlan(
        cycle_s=int(round(sum(greens) + len(greens) * clearance_each)),
        cycle_source="operator",
        yellow_s=cfg.YELLOW_S,
        all_red_s=cfg.ALL_RED_S,
        phases=[
            TimingPhase(
                name=phase.name,
                green_s=int(green),
                movements=[list(movement) for movement in phase.movements],
            )
            for phase, green in zip(phase_plan.phases, greens)
        ],
        min_green_s=int(cfg.MIN_GREEN_S),
        max_cycle_s=int(cfg.MAX_CYCLE_S),
    )
