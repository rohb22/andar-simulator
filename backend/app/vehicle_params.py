"""The one file that owns every vehicle parameter (AGENTS.md §6).

`VEHICLE_TYPES` is keyed by the class id used in the demand CSV
(`vehicle_class`) and in `vtypes.add.xml`. Every value is a guess that must be
replaced with a measured or cited figure and recorded in `docs/assumptions.md`.

Lane-based model only: motorcycles, tricycles and e-bikes occupy a full lane
position and queue like cars. Motorcycle filtering / lane sharing is out of
scope (AGENTS.md §1 and §6).

Lengths and widths are in metres, `accel` / `decel` in m/s², `maxSpeed` in
m/s, `minGap` in metres (SUMO's `<vType>` attribute units).
"""

# Vehicle classes, exactly the 8 ids of AGENTS.md §6 and docs/tasks/phase-1.md
# Task 1.4. The CSV must use these exact ids.
VEHICLE_TYPES = {
    # car: sedan, hatchback — the default vehicle.
    "car": {
        "vClass": "passenger",
        "length": 4.5,
        "width": 1.8,
        "accel": 2.6,
        "decel": 4.5,
        "maxSpeed": 16.67,
        "minGap": 2.5,
    },  # GUESS
    # suv: SUV, pickup, van/AUV — slightly longer than `car`.
    "suv": {
        "vClass": "passenger",
        "length": 4.8,
        "width": 1.9,
        "accel": 2.6,
        "decel": 4.5,
        "maxSpeed": 16.67,
        "minGap": 2.5,
    },  # GUESS
    "jeepney": {
        "vClass": "passenger",
        "length": 7.5,
        "width": 2.0,
        "accel": 1.3,
        "decel": 4.5,
        "maxSpeed": 13.89,
        "minGap": 2.5,
    },  # GUESS
    # DECISION: jeepney -> `passenger` (permission-safe; AGENTS.md §6 allowed
    # "bus or passenger"). Revisit only if Task 1.9 shows a permission problem.
    # bus: city and provincial bus — long, slow acceleration.
    "bus": {
        "vClass": "bus",
        "length": 12.0,
        "width": 2.5,
        "accel": 1.0,
        "decel": 4.5,
        "maxSpeed": 13.89,
        "minGap": 2.5,
    },  # GUESS
    # truck: light and heavy trucks — slow acceleration.
    "truck": {
        "vClass": "truck",
        "length": 8.0,
        "width": 2.4,
        "accel": 1.3,
        "decel": 4.5,
        "maxSpeed": 13.89,
        "minGap": 2.5,
    },  # GUESS
    # motorcycle: motorcycle, scooter — fast acceleration.
    "motorcycle": {
        "vClass": "motorcycle",
        "length": 2.1,
        "width": 0.8,
        "accel": 4.0,
        "decel": 4.5,
        "maxSpeed": 16.67,
        "minGap": 1.5,
    },  # GUESS
    # tricycle: motorized tricycle — slow, wider than a motorcycle.
    "tricycle": {
        "vClass": "moped",
        "length": 2.6,
        "width": 1.2,
        "accel": 1.8,
        "decel": 4.5,
        "maxSpeed": 8.33,
        "minGap": 1.5,
    },  # GUESS
    # ebike: e-bike, e-trike — slow top speed.
    "ebike": {
        "vClass": "moped",
        "length": 2.0,
        "width": 0.8,
        "accel": 1.5,
        "decel": 4.5,
        "maxSpeed": 6.94,
        "minGap": 1.5,
    },  # GUESS
    # DECISION: tricycle/ebike -> `moped` (they are mopeds in law/model terms).
    # Task 1.9 checks permissions; if banned on any approach, remap to
    # `passenger` and report.
}
