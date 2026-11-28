#!/usr/bin/env python3
"""Black-box smoke test for a running API, using only the Python stdlib.

Usage:
    python scripts/smoke_test.py [base_url]

Default base URL is http://127.0.0.1:8000, matching Docker Compose.
The script intentionally exercises:
  * several interference scenarios sharing one selected backup;
  * simultaneous backup registration and interference-list modification;
  * the current table's one-version snapshot;
  * multi-stage dress-rehearsal planning, including re-testing after a
    frequency change and cross-stage 2a-b detection.
"""

from __future__ import annotations

import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE_URL = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")


def request(method: str, path: str, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = Request(BASE_URL + path, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=10) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else {}
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{method} {path} -> {exc.code}: {body}") from exc


def main() -> int:
    status, health = request("GET", "/health")
    assert status == 200 and health["status"] == "ok"

    setup = {
        "name": "smoke-test",
        "mics": [
            {
                "mic_id": "m1",
                "main_frequency": 10,
                "backup_candidates": [20, 30],
            },
            {
                "mic_id": "m2",
                "main_frequency": 40,
                "backup_candidates": [50],
            },
        ],
        "interferences": [
            {"interference_id": "blocks-20", "occupied_frequencies": [10, 20]},
            {"interference_id": "only-main", "occupied_frequencies": [10]},
        ],
    }
    status, configured = request("POST", "/api/configuration", setup)
    assert status == 200
    assert configured["status"] == "feasible", configured
    selected = {
        item["mic_id"]: item["backup_frequency"]
        for item in configured["selected_backups"]
    }
    assert selected["m1"] == 30, selected

    rows = {row["interference_id"]: row for row in configured["switch_table"]}
    for scenario in ("blocks-20", "only-main"):
        switches = rows[scenario]["switches"]
        assert len(switches) == 1
        assert switches[0]["mic_id"] == "m1"
        assert switches[0]["to_frequency"] == 30

    # Repeat simultaneous writes so a read-modify-write lost update is likely
    # if transactions are not serialized correctly.
    for round_number in range(8):
        barrier = threading.Barrier(2)

        def register():
            barrier.wait()
            return request(
                "POST",
                "/api/registrations",
                {"mic_id": "m1", "backup_frequency": 30},
            )

        def update_interferences():
            barrier.wait()
            return request(
                "PUT",
                "/api/interferences",
                {
                    "interferences": [
                        {
                            "interference_id": "concurrent-a",
                            "name": f"round-{round_number}",
                            "occupied_frequencies": [10, 20],
                        },
                        {
                            "interference_id": "concurrent-b",
                            "occupied_frequencies": [10],
                        },
                    ]
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            register_result, interference_result = list(
                pool.map(lambda fn: fn(), [register, update_interferences])
            )
        assert register_result[0] == 200
        assert interference_result[0] == 200

    status, table = request("GET", "/api/table")
    assert status == 200
    assert table["status"] == "feasible", table
    assert table["effective_version"] is not None

    m1 = next(mic for mic in table["configuration"]["mics"] if mic["mic_id"] == "m1")
    assert m1["installed_backup"] == 30, m1

    interference_ids = [
        item["interference_id"]
        for item in table["configuration"]["interferences"]
    ]
    assert interference_ids == ["concurrent-a", "concurrent-b"], interference_ids
    assert table["configuration"]["interferences"][0]["name"] == "round-7"

    for row in table["switch_table"]:
        if row["interference_id"].startswith("concurrent-"):
            assert row["switches"][0]["to_frequency"] == 30

    rehearsal_report = run_rehearsal_smoke()

    print("SMOKE TEST PASSED")
    print(f"base_url={BASE_URL}")
    print(f"effective_version={table['effective_version']}")
    print("shared backup: m1 -> 30 in both concurrent-a and concurrent-b")
    print("concurrent registration + interference update: both persisted")
    print(rehearsal_report)
    return 0


# Frequencies chosen so that every pair and the triple of the three stages
# below is free of duplicate frequencies and 2a-b intermodulation.
REHEARSAL_STAGES = {
    "sA": {"mains": [920, 5400, 6310], "scenario": "stage-a-rf"},
    "sB": {"mains": [7980, 8390, 8710], "scenario": None},
    "sC": {"mains": [9860, 10050, 10570], "scenario": None},
}


def _configure_rehearsal_stage(stage_id: str, mains: list[int], scenario):
    payload = {
        "name": f"rehearsal-{stage_id}",
        "mics": [
            {
                "mic_id": f"m{index + 1}",
                "name": f"{stage_id}-{index + 1}",
                "main_frequency": frequency,
                "backup_candidates": [frequency + 30000, frequency + 40000],
            }
            for index, frequency in enumerate(mains)
        ],
        "interferences": (
            [
                {
                    "interference_id": scenario,
                    "name": "舞台射频干扰",
                    "occupied_frequencies": [mains[0]],
                }
            ]
            if scenario
            else []
        ),
    }
    status, body = request("POST", "/api/configuration", payload=payload)
    assert status == 200
    assert body["status"] == "feasible", body
    return body


def run_rehearsal_smoke() -> str:
    versions = {}
    set_backups = {}
    for stage_id, spec in REHEARSAL_STAGES.items():
        configured = _configure_rehearsal_stage(
            stage_id, spec["mains"], spec["scenario"]
        )
        versions[stage_id] = configured["effective_version"]
        set_backups[stage_id] = configured["selected_backups"][0][
            "backup_frequency"
        ]

    stages = [
        {
            "stage_id": stage_id,
            "name": stage_id,
            "version": versions[stage_id],
            "scenario": spec["scenario"],
        }
        for stage_id, spec in REHEARSAL_STAGES.items()
    ]
    reported_round = {
        "stage_ids": ["sA", "sB"],
        "stages": [
            {
                "stage_id": "sA",
                "version": versions["sA"],
                "scenario": REHEARSAL_STAGES["sA"]["scenario"],
            },
            {"stage_id": "sB", "version": versions["sB"]},
        ],
    }
    status, plan = request(
        "POST",
        "/api/rehearsals/plan",
        payload={
            "name": "smoke-rehearsal",
            "stages": stages,
            "completed_rounds": [reported_round],
        },
    )
    assert status == 200
    assert plan["status"] == "feasible", plan
    assert [pair["stage_ids"] for pair in plan["tested_pairs"]] == [["sA", "sB"]]
    assert plan["minimum_additional_rounds"] == 1
    assert sorted(plan["new_rounds"][0]["stage_ids"]) == ["sA", "sB", "sC"]
    assert plan["new_rounds"][0]["valid"] is True

    # Scenario iA occupies sA's first main, so the round must use the backup.
    stage_a_mics = {mic["mic_number"]: mic for mic in plan["stages"][0]["mics"]}
    assert stage_a_mics[1]["source"] == "backup"
    assert stage_a_mics[1]["frequency"] == set_backups["sA"]
    assert stage_a_mics[2]["source"] == "main"

    # Change sB's first frequency: the old round no longer matches, so the
    # pair must be retested.
    changed_b = _configure_rehearsal_stage(
        "sB", [7981, 8390, 8710], None
    )
    stages[1] = {
        "stage_id": "sB",
        "name": "sB",
        "version": changed_b["effective_version"],
    }
    status, replanned = request(
        "POST",
        "/api/rehearsals/plan",
        payload={
            "name": "smoke-rehearsal-after-change",
            "stages": stages,
            "completed_rounds": [reported_round],
        },
    )
    assert status == 200
    assert replanned["tested_pairs"] == [], replanned
    assert replanned["reported_rounds"][0]["frequency_mismatch_pairs"] == [
        ["sA", "sB"]
    ]
    pending = sorted(tuple(pair["stage_ids"]) for pair in replanned["pending_pairs"])
    assert pending == [("sA", "sB"), ("sA", "sC"), ("sB", "sC")], pending

    # A pair with identical frequencies must be reported as impossible, with
    # the conflicting stages and mic numbers.
    duplicate = _configure_rehearsal_stage(
        "sD", REHEARSAL_STAGES["sA"]["mains"], None
    )
    status, conflict = request(
        "POST",
        "/api/rehearsals/plan",
        payload={
            "stages": [
                {
                    "stage_id": "sD",
                    "name": "sD",
                    "version": duplicate["effective_version"],
                },
                {
                    "stage_id": "sA",
                    "name": "sA",
                    "version": versions["sA"],
                    "scenario": None,
                },
            ]
        },
    )
    assert status == 200
    assert conflict["status"] == "infeasible", conflict
    assert conflict["new_rounds"] is None
    assert {item["stage_id"] for item in conflict["conflict_stages"]} == {
        "sA",
        "sD",
    }
    conflict_mics = {
        (item["stage_id"], item["mic_number"]) for item in conflict["conflict_mics"]
    }
    assert ("sA", 1) in conflict_mics and ("sD", 1) in conflict_mics

    # Cross-stage 2a-b: 10, 20, 30 are pairwise clean but 2*20-10=30.
    cross_stages = []
    for index, frequency in enumerate([10, 20, 30], start=1):
        status, configured = request(
            "POST",
            "/api/configuration",
            payload={
                "name": f"cross-{index}",
                "mics": [
                    {
                        "mic_id": "m1",
                        "main_frequency": frequency,
                        "backup_candidates": [frequency + 30000],
                    }
                ],
            },
        )
        assert status == 200 and configured["status"] == "feasible"
        cross_stages.append(
            {
                "stage_id": f"x{index}",
                "name": f"x{index}",
                "version": configured["effective_version"],
            }
        )
    status, cross = request(
        "POST", "/api/rehearsals/plan", payload={"stages": cross_stages}
    )
    assert status == 200
    assert cross["status"] == "feasible", cross
    assert cross["minimum_additional_rounds"] == 3, cross
    assert all(len(item["stage_ids"]) == 2 for item in cross["new_rounds"])
    assert [len(item["microphones"]) for item in cross["new_rounds"]] == [2, 2, 2]

    return (
        "rehearsal: 3 stages plan -> 1 round; "
        "sB frequency change -> sA/sB retest; "
        "duplicate pair -> infeasible with sA/sD mic refs; "
        "cross-stage 2a-b triple -> 3 pair rounds"
    )


if __name__ == "__main__":
    raise SystemExit(main())
