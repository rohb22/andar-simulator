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

from app.optimize.tls import enforcer_net, junction_type, write_program_additional

# Scenario labels, read by the evaluator (Task 2.10) and plan text (Task 2.14).
BEFORE_LABEL = "before"
CANDIDATE_LABEL = "candidate"
ENFORCER_LABEL = "enforcer"

# The one junction type that already carries a signal program. Everything else
# (`priority`, `unregulated`, …) has none and needs the enforcer variant.
SIGNALIZED_TYPE = "traffic_light"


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
