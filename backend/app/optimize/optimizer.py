"""Optimize one time-of-day period: before vs candidates → the best plan (Task 2.13).

One call per period, reusing the modules that own each step:

1. **Period assignment** — ``store.period_for_bin`` (Task 2.2) puts whole count
   bins into one period. No bin for this period is ``no_data``: the period is
   refused with the AGENTS.md §7 message, never filled with invented demand.
2. **Flows once** — ``flows.build_period_flows`` (Task 2.4) writes the period's
   average-rate flows for ``warmup + eval`` seconds. The same file is used by
   every scenario of the period.
3. **Before** — ``baseline.before_scenario`` (Task 2.9) evaluated across
   ``cfg.SEEDS`` (Task 2.10), cached by content hash (Task 2.11).
4. **Phase plan + Webster baseline** — the plan in force is the project's
   stored ``<project>/net/phases.json`` or the per-approach default derived
   from the curated intersection (``phases.default_phases``, addenda P.1/C.1,
   Task C.3). ``webster.phase_y_for_plan``
   builds one flow ratio per phase's approach edge and ``webster_phases``
   (addendum P.2/P.4) splits the cycle across the K single-approach phases;
   the plan's movements are attached to each `TimingPhase` so the TLS writer
   greens exactly the stored movements (without them the program would be
   all-red). A saturated intersection is clamped to ``cfg.MAX_CYCLE_S`` and
   flagged, never silently presented as feasible. The operator's minimum hold is
the floor of every green, so a low-demand plan grows its cycle to fit K holds
plus clearance instead of asking an enforcer for a 7 s hold.
5. **Candidates** — ``candidates.generate_candidates`` (Task 2.7), each
   evaluated across the same seeds; the **lowest mean score** wins. An
   operator-set cycle stays fixed (Task 2.7 never varies it), so only the split
   is searched.
6. **Validation** — ``geh.geh_report`` (Task 2.12) at the granularity the upload
   actually supports (``geh_level(demand_format)``), against the observed
   totals of this period's own bins. No simulated per-movement counts means
   ``no_data`` — never a fabricated pass.

Honesty carried with every result (AGENTS.md §7, §9, §10):

* ``weights`` — the objective in force, stored with the numbers it produced;
* ``demand_basis`` and ``assumptions`` — verbatim from the upload/expansion, so
  a result built on assumed splits says so;
* ``cycle_source`` — ``"webster"`` or ``"operator"``, so a reader can tell who
  chose the cycle;
* ``constraints`` — ``min_hold_s`` / ``max_cycle_s`` / ``fixed_cycle_s`` and the
  ``binding`` list naming the bounds that actually shaped the chosen plan
  (empty = Webster optimum), so the plan can say *why* its cycle is that length;
* ``phases`` — the phase plan the split was built from (``name`` +
  ``movements`` per phase), so a result can be traced to its phase list;
* ``warning`` — present only when no candidate beat the before scenario.

Two implementation notes:

* Every run also loads a generated ``vtypes.add.xml``: the flows name vehicle
  types (``type="car"``, Task 1.6), and SUMO refuses a run whose flows name a
  type it does not know. The vType file is a mandatory input, not an override,
  so it is prepended to every scenario's additional files.
* For an unsignalized junction the ``traffic_light`` enforcer variant (Task 2.8)
  is rebuilt **once per period**, not once per candidate: the rebuild is a pure
  function of the plain network, and AGENTS.md §11 caps compute. Every candidate
  run of such a junction is labelled ``enforcer`` (decided from the *original*
  net, not the variant), so plan text uses the enforcer framing (Task 2.14). The
  per-plan program file is still written before each evaluation, and the run
  cache is keyed on the net each scenario actually runs.
* A program loaded from an additional file needs a **new** ``programID`` (SUMO
  docs, Traffic Lights: "This must be a new program name for the traffic light
  id"; the last loaded program is the active one). `tls.write_program_additional`
  writes the fresh ``andar_plan`` program id itself (Task 2.13 root fix), so a
  scenario's additional files are used exactly as the TLS writer produced them.

The work directory is ``<net folder>/optimize/<period id>`` (the CLI puts the net
under its ``--out``), so a run's flows, program files and rebuilt net stay next
to the network they belong to instead of in a shared scratch folder.
"""

import time
from dataclasses import asdict, replace
from pathlib import Path

from app.demand.flows import _covered_seconds, build_period_flows
from app.demand.store import period_for_bin
from app.optimize.baseline import (
    ENFORCER_LABEL,
    SIGNALIZED_TYPE,
    Baseline,
    baseline_scenario,
    candidate_scenario,
)
from app.optimize.candidates import generate_candidates
from app.optimize.evaluate import evaluate_across_seeds
from app.optimize.geh import geh_level, geh_report
from app.optimize.phases import (
    PhasePlan,
    default_phases,
    load_phases,
    phases_path,
    plan_from_phases,
)
from app.optimize.tls import enforcer_net, junction_type
from app.optimize.verdict import verdict_for_scores, verdict_not_feasible
from app.optimize.webster import (
    WebsterUnsatError,
    pcu_rates_by_approach,
    phase_y_for_plan,
    webster_phases,
)
from app.sim.curation import (
    arm_token_map,
    arm_tokens,
    arms as curated_arms,
    intersection_path,
    kept_edges,
    load_intersection,
    load_or_default,
    movements as curated_movements,
)
from app.sim.network import load_net
from app.sim.vtypes import write_vtypes

# How many candidates the result reports, best first (Task 2.13). A report
# length, not a model parameter, so it lives here rather than in config.py.
TOP_CANDIDATES = 10

# The upload formats (Task 2.1) whose pipeline this module understands.
_SUPPORTED_FORMATS = ("full", "simple_approach", "simple_intersection")

# AGENTS.md §7 wording, reused by the parser-facing messages.
_NO_DEMAND_HINT = "provide data (AGENTS §7: do not invent demand)"


def optimize_period(
    net_path,
    plain_prefix,
    junction_id: str,
    rows,
    period: tuple,
    cfg,
    cache,
    runner=None,
    demand_format: str = "full",
    assumptions: list = [],
    fixed_cycle_s: int | None = None,
    min_hold_s: int | None = None,
    progress_cb=None,
    baseline: Baseline | None = None,
) -> dict:
    """Optimize one ``config.PERIODS`` entry; return the result dict.

    `rows` are full-format ``CountsRow`` objects — real full-format data or the
    Task 2.3 expansion of simple data; this function cannot tell them apart.
    `demand_format` is the *upload's* format and decides the GEH granularity and
    the reported ``demand_basis``. `assumptions` is carried verbatim into the
    result. `fixed_cycle_s` is an operator-set cycle (e.g. 180 s): Webster then
    only splits it and every candidate keeps it. `min_hold_s` is the operator's
    minimum hold per phase (default ``cfg.MIN_HOLD_S``): it is a floor on every
    phase green, so the cycle grows to fit K holds plus clearance and the result
    says which bound shaped the plan (``constraints.binding``).

    `runner` follows the Task 2.10 contract (``None`` = run SUMO), so tests can
    inject canned metrics. `cache` is the Task 2.11 run cache (``None`` = off).

    `baseline` is the explicit comparison baseline (``None`` = the default,
    ``Baseline(mode="unregulated")``): ``"unregulated"`` runs the junction with
    no active control (a mapped signal is rebuilt as ``priority`` in the
    workdir), ``"imported"`` runs the net as imported, and ``"entered"`` runs
    the operator's own greens over the derived phases. The result reports the
    choice in ``baseline`` (``mode``, ``description``, ``cycle_s``,
    ``phases``), and the plan text gains a ``Compared with:`` line.

    The phase plan is read from ``<project>/net/phases.json`` beside the built
    net; with no stored plan the per-approach default is used (addendum P.1).
    Every candidate therefore greens exactly one stored approach per phase.

    `progress_cb`, when given, is called after each candidate evaluation as
    ``progress_cb(done, total, step)`` (e.g. ``(15, 41, "evaluating candidate
    15/41")``) so a long job can report where it is (Task 3.7). The default
    ``None`` keeps every existing caller — the CLI and the Phase-2 tests —
    exactly as it was.

    Returns either ``{"status": "no_data" | "saturated", "message", …}`` or a
    complete result with ``before``, ``after``, ``recommendation``, ``plan``,
    ``phases``, ``baseline``, ``candidates_top10``, ``weights``, ``seeds``,
    ``validation``, ``demand_basis``, ``assumptions``, ``cycle_source``,
    ``cache_hits`` and ``wall_time_s``. ``phases`` is the phase plan the split
    was built from
    (``[{name, movements}]``, in plan order). ``recommendation`` is
    ``{kind, text}`` — ``apply_rotation`` / ``keep_current`` from the two
    measured scores, or ``not_feasible`` (with the capacity facts) when no
    single-approach plan can serve the demand; the refusal's ``message`` is the
    same text.
    """
    if demand_format not in _SUPPORTED_FORMATS:
        raise ValueError(
            f"unknown demand format {demand_format!r}; expected one of "
            + ", ".join(_SUPPORTED_FORMATS)
        )
    hold_s = _hold_floor(cfg, min_hold_s)

    started = time.perf_counter()
    period_id, label, window_start, window_end = period
    window = f"{window_start}-{window_end}"

    # 1. Whole bins only, by the Task 2.2 rule; nothing assigned means nothing
    #    was counted, and this period must be refused rather than guessed.
    assigned = [
        row
        for row in rows
        if period_for_bin(row.time_start_s, row.time_end_s) == period_id
    ]
    if not assigned:
        return {
            "status": "no_data",
            "period_id": period_id,
            "period_label": label,
            "window": window,
            "message": (
                f"no counts for period {period_id} ({label} {window}) — "
                f"{_NO_DEMAND_HINT}"
            ),
            "demand_basis": _demand_basis(demand_format),
            "assumptions": list(assumptions),
        }

    weights = dict(cfg.SCORE_WEIGHTS)
    seeds = list(cfg.SEEDS)
    net = load_net(net_path)
    workdir = Path(net_path).parent / "optimize" / period_id

    # 1b. The curated intersection decides which arms exist (Task C.3). With
    #     nothing stored the default curation reproduces the old junction-wide
    #     behaviour, so an uncurated project is unchanged.
    document, arm_list, tokens = curation_for_project(net, net_path, junction_id)
    approach_edges = {tokens[arm.edge_id]: arm.edge_id for arm in arm_list}
    kept = kept_edges(document, net)
    kept_edge_ids = set(kept.entering) | set(kept.exiting)
    # The canonical metric keys: every kept arm's curated token (entering and
    # exiting), so per-approach metrics and GEH speak the same names as demand.
    approach_names = arm_token_map(net, document)

    # 2. Build the period's flows exactly once; every scenario shares them. The
    #    curated movements/edges mean an excluded arm never receives a flow.
    routes_path = build_period_flows(
        net,
        junction_id,
        assigned,
        period,
        cfg.WARMUP_S,
        cfg.EVAL_S,
        workdir / "flows.rou.xml",
        movements=curated_movements(document, net),
        approach_edges=approach_edges,
    )
    # The flows name vTypes, so every run must load their definitions.
    vtypes_path = write_vtypes(workdir / "vtypes.add.xml")
    # The same union-of-bins duration the flows were averaged over; using it for
    # the observed counts keeps the GEH rescale consistent with the demand rate.
    covered_seconds = _covered_seconds(assigned)

    # 3. The phase plan in force (stored net/phases.json, else the per-approach
    #    default derived from the curation). Loaded before the baseline run
    #    because an "entered" baseline lays the operator's greens over exactly
    #    these phases.
    phase_plan = _load_phase_plan(net, junction_id, net_path, document)

    # 4. The explicit comparison baseline (default: no active control). The
    #    result carries what "current" means, so a verdict can never say
    #    "the current control performs better" without naming it.
    baseline_request = Baseline() if baseline is None else baseline
    baseline_scenario_obj, baseline_info = baseline_scenario(
        net_path,
        plain_prefix,
        junction_id,
        baseline_request,
        phase_plan,
        workdir / "baseline",
    )
    if baseline_scenario_obj.net_path != net_path:
        # Rebuilt by netconvert, so it carries a fresh banner; normalise it or
        # the cache key would change on every period of every run.
        normalise_net_for_cache(baseline_scenario_obj.net_path)
    _add_vtypes(baseline_scenario_obj, vtypes_path)
    before_result = _evaluate(
        runner,
        baseline_scenario_obj,
        routes_path,
        seeds,
        cfg,
        junction_id,
        weights,
        cache,
        kept_edge_ids=kept_edge_ids,
        approach_names=approach_names,
    )

    # 5. Webster's K-phase split from this period's own demand.
    webster = _webster_plan(
        net,
        junction_id,
        phase_plan,
        assigned,
        covered_seconds,
        cfg,
        fixed_cycle_s,
        hold_s,
        arm_list,
        tokens,
    )
    if isinstance(webster, dict):  # saturated beyond what the phase plan can serve
        # The refusal IS the recommendation: the same text a skipped period
        # shows and a printed plan would carry. The job copies it into
        # `skipped_periods`, so every reader hears which arms are over capacity.
        recommendation = webster["recommendation"]
        return {
            "status": "saturated",
            "period_id": period_id,
            "period_label": label,
            "window": window,
            "message": recommendation["text"],
            "recommendation": recommendation,
            "demand_basis": _demand_basis(demand_format),
            "assumptions": list(assumptions),
            "phases": _phases_used(phase_plan),
            "baseline": baseline_info.as_dict(),
            "before": before_result,
            "weights": weights,
            "seeds": seeds,
            "cache_hits": before_result["cache_hits"],
            "wall_time_s": round(time.perf_counter() - started, 1),
        }
    plan, saturated, notes = webster

    # 5. Candidates around the Webster plan; the lowest mean score wins.
    candidates = generate_candidates(plan, cfg, cfg.MAX_CANDIDATES)
    # An unsignalized junction is *simulated* on a converted `traffic_light`
    # variant, so every candidate run of it is an enforcer variant (AGENTS §9).
    # The variant's own type says `traffic_light`, so `candidate_scenario` alone
    # would label these runs `"candidate"`; the original net is what says whether
    # the junction actually exists as a signal today. Read once, before the
    # variant is built, and stamped on every candidate below (Task 2.14 reads
    # this label to pick the enforcer wording).
    converted = junction_type(net_path, junction_id) != SIGNALIZED_TYPE
    candidate_net = _candidate_net(net_path, plain_prefix, junction_id, workdir)
    candidate_workdir = workdir / "candidates"

    evaluations = []
    for index, candidate in enumerate(candidates, start=1):
        scenario = candidate_scenario(
            candidate_net, plain_prefix, junction_id, candidate, candidate_workdir
        )
        if converted:
            scenario = replace(scenario, label=ENFORCER_LABEL)
        _add_vtypes(scenario, vtypes_path)
        evaluations.append(
            (
                candidate,
                _evaluate(
                    runner,
                    scenario,
                    routes_path,
                    seeds,
                    cfg,
                    junction_id,
                    weights,
                    cache,
                    kept_edge_ids=kept_edge_ids,
                    approach_names=approach_names,
                ),
            )
        )
        if progress_cb is not None:
            progress_cb(
                index,
                len(candidates),
                f"evaluating candidate {index}/{len(candidates)}",
            )

    best_plan, after = min(evaluations, key=lambda entry: entry[1]["score_mean"])

    # 6. GEH at the upload's own granularity, against this period's counts.
    validation = _validation(
        assigned, after, demand_format, cfg.EVAL_S, covered_seconds
    )

    cache_hits = before_result["cache_hits"] + sum(
        evaluation["cache_hits"] for _plan, evaluation in evaluations
    )
    top = sorted(
        (
            {
                "plan": candidate,
                "score_mean": evaluation["score_mean"],
                "score_std": evaluation["score_std"],
            }
            for candidate, evaluation in evaluations
        ),
        key=lambda entry: entry["score_mean"],
    )[:TOP_CANDIDATES]

    result = {
        "status": "complete",
        "period_id": period_id,
        "period_label": label,
        "window": window,
        "demand_basis": _demand_basis(demand_format),
        "assumptions": list(assumptions),
        "weights": weights,
        "seeds": seeds,
        "before": before_result,
        "after": after,
        # What "current" means for this comparison, in finished words. Carried
        # with the numbers so the verdict and the plan text can name it.
        "baseline": baseline_info.as_dict(),
        # The verdict first: an operator needs to know whether to apply the
        # rotation before reading any table. The same text closes the plan.
        "recommendation": verdict_for_scores(before_result, after),
        "plan": best_plan,
        "phases": _phases_used(phase_plan),
        "cycle_source": best_plan.cycle_source,
        "constraints": _constraints(cfg, best_plan, fixed_cycle_s, hold_s),
        "saturated": saturated,
        "candidates_top10": top,
        "candidates_evaluated": len(evaluations),
        "validation": validation,
        "cache_hits": cache_hits,
        "wall_time_s": round(time.perf_counter() - started, 1),
    }
    # The phase plan's own warnings (an approach with no real movements, or one
    # left out of the plan) belong with the numbers: they say a movement never
    # gets green (addendum P.1, AGENTS.md §9).
    notes = [*notes, *phase_plan.warnings]
    if notes:
        result["notes"] = notes
    if after["score_mean"] > before_result["score_mean"]:
        # AGENTS.md §9/§13: a worse candidate is reported, never quietly dropped.
        result["warning"] = (
            "no candidate improved on the before scenario — inspect demand, "
            "caps, and the network"
        )
    return result


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _hold_floor(cfg, min_hold_s: int | None) -> int:
    """The effective per-phase hold: the request, or the config default.

    Out of the allowed ``MIN_HOLD_MIN..MIN_HOLD_MAX`` range is a caller error,
    never a silent clamp (AGENTS.md §14): the API turns it into ``400`` and the
    CLI refuses it. ``MIN_GREEN_S`` can only raise the floor, never lower it.
    """
    hold = int(cfg.MIN_HOLD_S) if min_hold_s is None else int(min_hold_s)
    low = int(getattr(cfg, "MIN_HOLD_MIN", hold))
    high = int(getattr(cfg, "MIN_HOLD_MAX", hold))
    if not low <= hold <= high:
        raise ValueError(
            f"minimum hold {hold} s is outside the allowed {low}-{high} s range "
            "— choose a hold inside that range"
        )
    return max(int(cfg.MIN_GREEN_S), hold)


def _constraints(cfg, plan, fixed_cycle_s, hold_s: int) -> dict:
    """Which bounds actually shaped the chosen plan, in plain keys.

    ``binding`` is empty when the plan is the Webster optimum: no operator clamp
    or maximum cycle held it. A minimum hold binds when the chosen cycle is the
    K-hold floor or a phase sits exactly on the hold; a maximum cycle binds when
    the chosen cycle is the configured ceiling; a fixed cycle always binds,
    because a human chose it.
    """
    binding: list[str] = []
    if fixed_cycle_s is not None:
        binding.append("fixed_cycle")
    else:
        clearance_s = plan.yellow_s + plan.all_red_s
        floor_cycle = int(round(len(plan.phases) * (hold_s + clearance_s)))
        if hold_s > int(cfg.MIN_GREEN_S) and (
            plan.cycle_s == floor_cycle
            or any(phase.green_s == hold_s for phase in plan.phases)
        ):
            binding.append("min_hold")
        if int(plan.cycle_s) == int(cfg.MAX_CYCLE_S):
            binding.append("max_cycle")

    return {
        "min_hold_s": int(hold_s),
        "max_cycle_s": int(cfg.MAX_CYCLE_S),
        "fixed_cycle_s": fixed_cycle_s,
        "binding": binding,
    }


def _demand_basis(demand_format: str) -> str:
    """Plain-language origin of the demand, carried with every result."""
    return (
        "observed (full)"
        if demand_format == "full"
        else "observed totals + assumed splits"
    )


def normalise_net_for_cache(net_path) -> Path:
    """Drop netconvert's generation banner so an identical net hashes identically.

    netconvert's `.net.xml` starts with an XML comment carrying the generation
    timestamp and the absolute output paths, so two rebuilds of the same network
    differ in those bytes. The run cache (Task 2.11) hashes the net file, which
    would therefore miss on every rebuild and never answer a later CLI run
    (AGENTS.md §11: cache by network, demand, plan and seed). The banner is a
    comment — no simulation meaning — so removing it changes nothing about the
    network, only what the cache can recognise.

    Rewritten in place and returned for chaining.
    """
    path = Path(net_path)
    text = path.read_text(encoding="utf-8")
    start = text.find("<!--")
    end = text.find("-->")
    if start != -1 and end != -1 and start < end:
        # newline="" keeps the file's own line endings byte-for-byte.
        path.write_text(text[:start] + text[end + 3 :], encoding="utf-8", newline="")
    return path


def _add_vtypes(scenario, vtypes_path: Path) -> None:
    """Prepend the mandatory vType definitions to a scenario's additional files.

    `build_period_flows` writes ``<flow type="car">``; SUMO fails a run whose
    flows name an unknown vType. The vtypes file is not an override of the
    network, which is what ``Scenario.additional_paths`` otherwise lists, so it
    is added here rather than pretending the scenario owns it.
    """
    scenario.additional_paths = [Path(vtypes_path)] + list(scenario.additional_paths)


def _centre_with_most_entering_arms(document, net) -> str:
    """The centre junction with the most kept entering arms (first wins ties).

    Explicit, deterministic rule for a curation that lists more than one centre:
    the junction that receives most of the demand is the one whose TLS program
    the plan must be written to. A tie keeps the first id in document order,
    because a human's click order is as good a tie-breaker as any and it never
    changes between runs.
    """
    best_id = document.center_junctions[0]
    best_count = -1
    for centre_id in document.center_junctions:
        count = 0
        for edge_id, entry in document.edges.items():
            if entry.role != "entering" or not net.hasEdge(edge_id):
                continue
            edge = net.getEdge(edge_id)
            from_id = edge.getFromNode().getID()
            to_id = edge.getToNode().getID()
            if from_id == to_id == centre_id:
                continue  # both endpoints at the centre: a joint, never an arm
            if from_id == centre_id or to_id == centre_id:
                count += 1
        if count > best_count:
            best_id, best_count = centre_id, count
    return best_id


def effective_junction_id(project, net, document=None) -> str:
    """The junction the project is *actually* curated around (curation wins).

    A project row's ``junction_id`` is the legacy guess imported from OSM; once
    a human stores a curation (``<project>/net/intersection.json``) the centre
    junction(s) there are the decision. Deriving phases from the curation while
    validating them against the legacy row made the job fail with
    ``PhaseValidationError`` whenever the two differed, so every job path asks
    this helper instead.

    With a stored curation the first centre is used, or — when several centres
    are listed — the one with the most kept entering arms (ties: first in
    document order, see ``_centre_with_most_entering_arms``). Without one, the
    project row's junction is returned unchanged, so an uncurated project
    behaves exactly as before. `project` may be ``None`` when `document` is
    supplied (the CLI has a document but no project row).
    """
    if document is None and project is not None and project.get("id"):
        # Imported lazily: the API layer imports this module, so a top-level
        # import here would be a cycle.
        from app.api.projects import _project_dir

        document = load_intersection(
            intersection_path(_project_dir(project["id"]))
        )
    if document is not None and document.center_junctions:
        return _centre_with_most_entering_arms(document, net)
    return (project or {}).get("junction_id") or ""


def curation_for_project(net, net_path, junction_id: str):
    """The project's stored curation, or the junction's default (Task C.3).

    Returns ``(document, arm_list, tokens)``: the curation document, its kept
    **entering** arms only, and the token each of those arms is addressed by in
    demand rows (`app.sim.curation.arm_tokens`, the same rule the upload used).
    The project folder is the net's grandparent (``<project>/net/net.net.xml``),
    which is also where the CLI writes its net. With no stored curation the
    default curation reproduces the old whole-junction behaviour, so an
    uncurated project and the raw ``--osm`` CLI path are unchanged.
    """
    project_dir = Path(net_path).parent.parent
    document = load_or_default(
        intersection_path(project_dir), net, center_junctions=junction_id
    )
    arm_list = [
        arm for arm in curated_arms(document, net) if arm.role == "entering"
    ]
    return document, arm_list, arm_tokens(arm_list)


def _evaluate(
    runner,
    scenario,
    routes_path,
    seeds,
    cfg,
    junction_id,
    weights,
    cache,
    kept_edge_ids=None,
    approach_names=None,
) -> dict:
    """`evaluate_across_seeds` with this project's window, keyed on the run net.

    The cache key is built from ``scenario.net_path`` — the net the run actually
    loads (a candidate may run a rebuilt enforcer variant) — so two different
    networks can never share one cache entry (AGENTS.md §11).

    `kept_edge_ids` are the curated intersection's edges: the real runner then
    reports no metric for an excluded arm (Task C.3). `approach_names` keys those
    metrics and the GEH pairs by the curated arm tokens.
    """
    return evaluate_across_seeds(
        runner,
        scenario,
        routes_path,
        seeds,
        warmup_s=cfg.WARMUP_S,
        eval_s=cfg.EVAL_S,
        end_s=cfg.WARMUP_S + cfg.EVAL_S,
        net_path=scenario.net_path,
        junction_id=junction_id,
        weights=weights,
        cache=cache,
        kept_edges=kept_edge_ids,
        approach_names=approach_names,
    )


def _candidate_net(net_path, plain_prefix, junction_id: str, workdir: Path) -> Path:
    """The net candidates run on: the base net unless it must be converted.

    An unsignalized junction needs the `traffic_light` enforcer variant (Task
    2.8) before a program can be written. It is rebuilt once here, because the
    rebuild depends only on the plain network — rebuilding it per candidate
    would repeat identical netconvert work for every plan (AGENTS.md §11).
    """
    if junction_type(net_path, junction_id) == SIGNALIZED_TYPE:
        return Path(net_path)
    variant = Path(
        enforcer_net(net_path, plain_prefix, junction_id, workdir / "enforcer")[
            "net_path"
        ]
    )
    # Rebuilt by netconvert, so it carries a fresh banner; normalise it or the
    # cache key would change on every period of every run.
    return normalise_net_for_cache(variant)


def _load_phase_plan(net, junction_id: str, net_path, document) -> PhasePlan:
    """The phase plan the optimizer splits: stored ``net/phases.json`` or default.

    The file lives beside the built network at ``<project>/net/phases.json``
    (``phases.PHASES_REL``, docs/api.md), which is the same folder as
    ``net.net.xml`` for both a project folder and the CLI's ``--out`` tree. With
    no stored plan the default is built from the curated intersection (names and
    order from the curation, addendum C.1), so optimize runs before anyone edits
    the plan. A malformed stored file raises rather than silently reverting to
    the default (AGENTS.md §14, no silent fallbacks).
    """
    stored = load_phases(phases_path(Path(net_path).parent.parent))
    if stored is None:
        return default_phases(net, junction_id, document=document)
    # A stored plan is an explicit human choice; the curation still scopes the
    # unassigned/warning report, so an excluded arm is never listed.
    return plan_from_phases(
        net, junction_id, stored, source="stored", document=document
    )


def _phases_used(phase_plan: PhasePlan) -> list[dict]:
    """The plan used, in result shape: ``[{name, movements}]`` per phase."""
    return [
        {
            "name": phase.name,
            "movements": [list(movement) for movement in phase.movements],
        }
        for phase in phase_plan.phases
    ]


def _with_movements(plan, phase_plan: PhasePlan):
    """Attach the phase plan's movements to the timing phases, in plan order.

    Webster only computes greens from flow ratios, while the TLS writer (P.3)
    greens a phase by its ``(from_edge, to_edge)`` movements. A plan without
    them greens nothing (an all-red program), so the movements of the plan the
    split was built from are copied here — same order, same approach each.
    """
    if len(plan.phases) != len(phase_plan.phases):
        raise ValueError(
            f"the Webster plan has {len(plan.phases)} phases but the phase plan "
            f"has {len(phase_plan.phases)} — both must come from the same plan"
        )
    return replace(
        plan,
        phases=[
            replace(
                timing,
                movements=[list(movement) for movement in source.movements],
            )
            for timing, source in zip(plan.phases, phase_plan.phases)
        ],
    )


def _webster_plan(
    net,
    junction_id,
    phase_plan: PhasePlan,
    assigned,
    covered_seconds,
    cfg,
    fixed_cycle_s,
    min_hold_s,
    arm_list,
    tokens,
):
    """Webster's K-phase plan, or a ``{"message"}`` dict when unservable.

    One flow ratio per phase, taken from that phase's own approach edge
    (``phase_y_for_plan``): the token→edge map comes from the curated entering
    arms, the PCU rates from the period's rows. Only kept arms are mapped, so an
    excluded edge can never contribute demand to a green split. The operator
    cycle, when given, is split and never changed; `min_hold_s` is the floor
    every phase green is held to.

    A saturated intersection (``WebsterUnsatError``) is retried at
    ``cfg.MAX_CYCLE_S`` and flagged ``saturated``: the honest response to
    demand the phases cannot size is the longest allowed cycle plus a warning,
    not a plan that pretends to be feasible. An operator-set cycle is never
    replaced — if it cannot serve the demand the period is refused.

    Returns ``(TimingPlan, saturated: bool, notes: list[str])`` or
    ``{"message": str, "recommendation": dict}``. The returned plan carries the
    phase plan's movements; the refusal's recommendation names the total Y and
    each arm's flow ratio (``verdict_not_feasible``).
    """
    pcu_by_approach = pcu_rates_by_approach(assigned, covered_seconds)
    # Kept entering arms only: a row for an excluded edge (impossible behind an
    # upload, but a direct caller could pass one) contributes no PCU here.
    pcu_by_edge = {
        arm.edge_id: pcu_by_approach[tokens[arm.edge_id]]
        for arm in arm_list
        if tokens[arm.edge_id] in pcu_by_approach
    }
    lanes_by_edge = {arm.edge_id: arm.lanes for arm in arm_list}
    phase_y = phase_y_for_plan(
        pcu_by_edge, lanes_by_edge, [phase.from_edge for phase in phase_plan.phases]
    )
    names = [phase.name for phase in phase_plan.phases]
    notes: list[str] = []

    try:
        return (
            _with_movements(
                webster_phases(
                    phase_y,
                    cfg,
                    fixed_cycle_s=fixed_cycle_s,
                    names=names,
                    min_hold_s=min_hold_s,
                ),
                phase_plan,
            ),
            False,
            notes,
        )
    except WebsterUnsatError as error:
        if fixed_cycle_s is not None:
            recommendation = _not_feasible(names, phase_y)
            return {
                "message": recommendation["text"],
                "recommendation": recommendation,
                "detail": str(error),
            }
        notes.append(
            f"Webster could not size a free cycle ({error}); clamped to "
            f"{cfg.MAX_CYCLE_S} s and flagged saturated"
        )

    try:
        plan = webster_phases(
            phase_y,
            cfg,
            fixed_cycle_s=cfg.MAX_CYCLE_S,
            names=names,
            min_hold_s=min_hold_s,
        )
    except WebsterUnsatError as error:
        recommendation = _not_feasible(names, phase_y)
        return {
            "message": recommendation["text"],
            "recommendation": recommendation,
            "detail": str(error),
        }
    # A clamped Webster cycle is still Webster's, not an operator's choice.
    return _with_movements(replace(plan, cycle_source="webster"), phase_plan), True, notes


def _not_feasible(names: list[str], phase_y: list[float]) -> dict:
    """The ``not_feasible`` verdict for the phase plan's own flow ratios."""
    return verdict_not_feasible(names, phase_y)


def _validation(
    assigned, after: dict, demand_format: str, eval_s, covered_seconds: int
) -> dict:
    """GEH report at the upload's own granularity, or an honest ``no_data``."""
    level = geh_level(demand_format)
    obs_counts = _observed_counts(assigned, demand_format)
    sim_pairs_mean = after.get("sim_pairs_mean")
    if sim_pairs_mean is None:
        # No simulated movement counts (an injected runner, or a cached payload
        # from one): comparing nothing is not a pass (AGENTS.md §10).
        return {
            "status": "no_data",
            "level": level,
            "pct_under_5": 0.0,
            "pairs": [],
            "note": (
                "the run reported no per-movement counts, so GEH was not "
                "computed — no validation result is invented"
            ),
        }
    return geh_report(obs_counts, sim_pairs_mean, level, eval_s, covered_seconds)


def _observed_counts(assigned, demand_format: str) -> dict:
    """This period's uploaded counts, aggregated at the data's OWN granularity.

    Full data can speak per ``(approach, turn)``; ``simple_approach`` only per
    approach; ``simple_intersection`` only as one total. Summing the (expanded)
    rows at that granularity reproduces the uploaded counts exactly, because the
    Task 2.3 expansion conserves every vehicle.
    """
    if demand_format == "full":
        totals: dict = {}
        for row in assigned:
            key = (row.approach, row.turn)
            totals[key] = totals.get(key, 0) + row.count
        return totals
    if demand_format == "simple_approach":
        totals = {}
        for row in assigned:
            totals[row.approach] = totals.get(row.approach, 0) + row.count
        return totals
    # simple_intersection: one comparison of the intersection totals.
    return {None: sum(row.count for row in assigned)}


def result_for_json(result: dict) -> dict:
    """JSON-ready copy of one period result (dataclasses → dicts, keys → str).

    The in-memory result keeps `TimingPlan`/`Assumption` objects so later code
    can read attributes; exporting must not depend on the caller remembering to
    convert them. A tuple key (``sim_pairs``' ``(approach, turn)``) becomes
    ``"N/T"`` — JSON object keys must be strings, and the joined form stays
    readable instead of turning into a Python repr.
    """
    if isinstance(result, dict):
        return {
            (_key_text(key)): result_for_json(value)
            for key, value in result.items()
        }
    if isinstance(result, (list, tuple)):
        return [result_for_json(value) for value in result]
    if hasattr(result, "__dataclass_fields__"):
        return result_for_json(asdict(result))
    return result


def _key_text(key) -> str:
    """One dict key as a JSON object key (tuple keys join their parts)."""
    if isinstance(key, tuple):
        return "/".join(str(part) for part in key)
    return str(key)
