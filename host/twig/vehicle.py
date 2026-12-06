"""TWIG INDUSTRIAL VEHICLE CONTROL TWIN: a virtual reference workload (not a real vehicle product).

Provides the architecture contract, a scheduling-model configuration and the 3D scene layout.
Everything produced from this module is provenance "simulation" or "model".
"""
from __future__ import annotations

PROCS = [  # name, role, prio, label, group
    ("sensor_gw", "infra", 52, "Sensor Gateway"),
    ("sensor_sim", "infra", 50, "Camera/Radar/IMU Simulator"),
    ("fusion", "critical", 46, "Sensor Fusion"),
    ("estimator", "critical", 44, "State Estimator"),
    ("planner", "critical", 42, "Trajectory Planner"),
    ("advisor_ai", "advisory", 10, "Advisory AI (untrusted)"),
    ("arbiter", "critical", 58, "Independent Safety Arbiter"),
    ("ctl_gw", "critical", 56, "QNX Control Gateway"),
    ("actuator_sim", "critical", 54, "Actuator Simulator"),
    ("twig_sup", "infra", 40, "TWIG Supervisor"),
]
EDGES = [  # client -> server (synchronous MsgSend), reply budget us
    ("sensor_gw", "sensor_sim", 400), ("fusion", "sensor_gw", 500), ("estimator", "fusion", 600),
    ("planner", "estimator", 600), ("advisor_ai", "planner", 5000), ("arbiter", "planner", 800),
    ("ctl_gw", "arbiter", 500), ("actuator_sim", "ctl_gw", 400), ("twig_sup", "fusion", 2000),
]


def contract() -> dict:
    return {"name": "twig-industrial-vehicle-twin", "version": 1,
            "processes": [{"name": n, "role": r, "prio": p, "policy": "FIFO", "label": l} for n, r, p, l in PROCS],
            "ipc": [{"from": a, "to": b, "reply_budget_us": bud} for a, b, bud in EDGES],
            "isolation": [{"from_role": "advisory", "to_role": "critical"}],   # advisory may only be *called* by trusted code
            "safe_state": {"owner": "arbiter", "action": "zero actuator command, hold brakes"}}


def scene() -> dict:
    return {"name": "TWIG INDUSTRIAL VEHICLE CONTROL TWIN", "note": "virtual engineering example, not a real vehicle",
            "processes": [{"name": n, "role": r, "prio": p, "label": l} for n, r, p, l in PROCS],
            "edges": [{"from": a, "to": b, "budget_us": bud} for a, b, bud in EDGES],
            "sensors": ["camera", "radar", "imu"]}


def sched_config(fault: str | None = None) -> dict:
    """Scheduling-model configuration. fault: None | 'fusion_overrun' | 'cpu_hog' (deterministic injections)."""
    fus = 8500 if fault == "fusion_overrun" else 600
    th = [
        {"name": "arbiter", "prio": 58, "period_us": 10000, "steps": [["cpu", 300], ["call", "planner_srv", 500], ["cpu", 100]], "deadline_us": 10000},
        {"name": "fusion", "prio": 46, "period_us": 10000, "steps": [["cpu", fus], ["call", "sensor_srv", 300], ["cpu", 200]], "deadline_us": 10000},
        {"name": "estimator", "prio": 44, "period_us": 10000, "steps": [["cpu", 800]], "deadline_us": 10000},
        {"name": "planner_srv", "prio": 42, "server": True},
        {"name": "sensor_srv", "prio": 30, "server": True},
        {"name": "advisor_ai", "prio": 10, "period_us": 20000, "steps": [["cpu", 6000]], "deadline_us": 20000},
    ]
    if fault == "cpu_hog":
        th.append({"name": "cpu_hog", "prio": 50, "period_us": 10000, "steps": [["cpu", 9000]], "deadline_us": 10000})
    return {"cpus": 1, "inherit": True, "threads": th}
