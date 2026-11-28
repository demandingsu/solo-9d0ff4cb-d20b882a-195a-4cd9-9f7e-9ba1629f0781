import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.rehearsal import check_round, plan_rehearsal


def _plan(stage_id, frequencies, scenario=None):
    return {
        "stage_id": stage_id,
        "stage_name": stage_id.upper(),
        "version": 1,
        "scenario": scenario,
        "scenario_name": scenario or "平时主频",
        "occupied_frequencies": [],
        "mics": [
            {
                "mic_id": f"m{index + 1}",
                "mic_number": index + 1,
                "name": None,
                "frequency": frequency,
                "source": "main",
            }
            for index, frequency in enumerate(frequencies)
        ],
    }


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path / "rehearsal-test.db"))
    with TestClient(app) as test_client:
        yield test_client


def _configure(client, name, frequencies, occupied_by_scenario=None):
    payload = {
        "name": name,
        "mics": [
            {
                "mic_id": f"m{index + 1}",
                "name": f"{name}麦{index + 1}",
                "main_frequency": frequency,
                "backup_candidates": [frequency + 30000, frequency + 40000],
            }
            for index, frequency in enumerate(frequencies)
        ],
        "interferences": [
            {
                "interference_id": scenario_id,
                "occupied_frequencies": occupied,
            }
            for scenario_id, occupied in (occupied_by_scenario or {}).items()
        ],
    }
    response = client.post("/api/configuration", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "feasible", body
    return body


# Pairwise-clean frequencies; the triple 10/20/30 is the classic 2a-b case.
PAIRWISE_TRIPLE = {
    "s1": [10],
    "s2": [20],
    "s3": [30],
}


def test_cross_stage_reflection_detected_in_one_round():
    result = check_round(
        [
            _plan("s1", [10]),
            _plan("s2", [20]),
            _plan("s3", [30]),
        ]
    )
    assert result["valid"] is False
    conflict = result["conflicts"][0]
    assert conflict["code"] == "reflection_hits_third_frequency"
    assert conflict["stage_ids"] == ["s1", "s2", "s3"]
    assert {ref["stage_id"] for ref in conflict["mic_refs"]} == {"s1", "s2", "s3"}


def test_duplicate_frequency_across_stages_is_detected():
    result = check_round([_plan("s1", [500]), _plan("s2", [500])])
    assert result["valid"] is False
    assert result["conflicts"][0]["code"] == "duplicate_frequency"
    assert result["conflicts"][0]["stage_ids"] == ["s1", "s2"]


def test_minimum_rounds_cover_all_pairs_when_triple_conflicts():
    # Every pair is clean, but the triple is not; so 3 rounds are required.
    result = plan_rehearsal(
        [_plan("s1", [10]), _plan("s2", [20]), _plan("s3", [30])]
    )
    assert result["status"] == "feasible"
    assert result["minimum_additional_rounds"] == 3
    assert [sorted(item["stage_ids"]) for item in result["new_rounds"]] == [
        ["s1", "s2"],
        ["s1", "s3"],
        ["s2", "s3"],
    ]


def test_compatible_stages_need_only_one_round():
    result = plan_rehearsal(
        [
            _plan("s1", [1, 2, 4]),
            _plan("s2", [8, 16, 32]),
            _plan("s3", [64, 128, 256]),
            _plan("s4", [512, 1024, 2048]),
        ]
    )
    assert result["status"] == "feasible"
    assert result["minimum_additional_rounds"] == 1
    assert sorted(result["new_rounds"][0]["stage_ids"]) == [
        "s1",
        "s2",
        "s3",
        "s4",
    ]


def test_reported_round_marks_pair_tested():
    result = plan_rehearsal(
        [_plan("s1", [10]), _plan("s2", [20]), _plan("s3", [30])],
        [{"stage_ids": ["s1", "s2"]}],
    )
    assert result["tested_pairs"] == [
        {"stage_ids": ["s1", "s2"], "reported_in_round": 1}
    ]
    assert sorted(tuple(pair["stage_ids"]) for pair in result["pending_pairs"]) == [
        ("s1", "s3"),
        ("s2", "s3"),
    ]
    assert result["minimum_additional_rounds"] == 2


def test_impossible_pair_reports_conflicting_stages_and_mic_numbers():
    result = plan_rehearsal([_plan("s1", [500]), _plan("s2", [500])])
    assert result["status"] == "infeasible"
    assert result["new_rounds"] is None
    assert {item["stage_id"] for item in result["conflict_stages"]} == {
        "s1",
        "s2",
    }
    refs = {(item["stage_id"], item["mic_number"], item["frequency"])
            for item in result["conflict_mics"]}
    assert ("s1", 1, 500) in refs and ("s2", 1, 500) in refs


def test_api_plans_rounds_and_uses_scenario_transmit_frequencies(client):
    stage_a = _configure(
        client, "A", [920, 5400, 6310], {"iA": [920]}
    )
    stage_b = _configure(client, "B", [7980, 8390, 8710], {"iB": [7980]})
    stage_c = _configure(client, "C", [9860, 10050, 10570], {})

    response = client.post(
        "/api/rehearsals/plan",
        json={
            "name": "开场联排",
            "stages": [
                {
                    "stage_id": "sA",
                    "name": "主舞台",
                    "version": stage_a["effective_version"],
                    "scenario": "iA",
                },
                {
                    "stage_id": "sB",
                    "name": "副舞台",
                    "version": stage_b["effective_version"],
                },
                {"stage_id": "sC", "name": "侧舞台", "version": stage_c["effective_version"]},
            ],
            "completed_rounds": [
                {
                    "stage_ids": ["sA", "sB"],
                    "stages": [
                        {
                            "stage_id": "sA",
                            "version": stage_a["effective_version"],
                            "scenario": "iA",
                        },
                        {
                            "stage_id": "sB",
                            "version": stage_b["effective_version"],
                        },
                    ],
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "feasible"
    assert body["minimum_additional_rounds"] == 1
    assert len(body["new_rounds"]) == 1
    round_one = body["new_rounds"][0]
    assert sorted(round_one["stage_ids"]) == ["sA", "sB", "sC"]
    assert round_one["valid"] is True

    # sA's first mic is switched by scenario iA, so the round uses its backup.
    stage_a_mics = {
        mic["mic_number"]: mic for mic in body["stages"][0]["mics"]
    }
    assert stage_a_mics[1]["frequency"] == stage_a["selected_backups"][0][
        "backup_frequency"
    ]
    assert stage_a_mics[1]["source"] == "backup"
    assert stage_a_mics[2]["frequency"] == 5400
    assert stage_a_mics[2]["source"] == "main"

    round_mics = {
        (mic["stage_id"], mic["mic_number"]): mic["frequency"]
        for mic in round_one["microphones"]
    }
    assert round_mics[("sA", 1)] == stage_a_mics[1]["frequency"]


def test_api_frequency_change_requires_retesting_the_pair(client):
    stage_a = _configure(client, "A", [920, 5400, 6310], {"iA": [920]})
    stage_b = _configure(client, "B", [7980, 8390, 8710], {"iB": [7980]})
    stage_c = _configure(client, "C", [9860, 10050, 10570], {})

    request_body = {
        "stages": [
            {
                "stage_id": "sA",
                "version": stage_a["effective_version"],
                "scenario": "iA",
            },
            {"stage_id": "sB", "version": stage_b["effective_version"]},
            {"stage_id": "sC", "version": stage_c["effective_version"]},
        ],
        "completed_rounds": [
            {
                "stage_ids": ["sA", "sB"],
                "stages": [
                    {
                        "stage_id": "sA",
                        "version": stage_a["effective_version"],
                        "scenario": "iA",
                    },
                    {
                        "stage_id": "sB",
                        "version": stage_b["effective_version"],
                    },
                ],
            }
        ],
    }
    first = client.post("/api/rehearsals/plan", json=request_body).json()
    assert first["tested_pairs"] == [
        {"stage_ids": ["sA", "sB"], "reported_in_round": 1}
    ]

    # Change sB's first mic frequency; the old round no longer matches.
    changed_b = {
        "name": "B2",
        "mics": [
            {"mic_id": "m1", "main_frequency": 7981,
             "backup_candidates": [37981]},
            {"mic_id": "m2", "main_frequency": 8390,
             "backup_candidates": [38390]},
            {"mic_id": "m3", "main_frequency": 8710,
             "backup_candidates": [38710]},
        ],
        "interferences": [{"interference_id": "iB", "occupied_frequencies": [7981]}],
    }
    # The completed-round detail still refers to the old version, whose
    # frequencies no longer match; the pair must therefore be retested.
    new_b = client.post("/api/configuration", json=changed_b).json()
    assert new_b["status"] == "feasible"

    request_body["stages"][1]["version"] = new_b["effective_version"]
    second = client.post("/api/rehearsals/plan", json=request_body).json()
    assert second["status"] == "feasible"
    assert second["tested_pairs"] == []
    assert second["reported_rounds"][0]["frequency_mismatch_pairs"] == [
        ["sA", "sB"]
    ]
    assert [sorted(pair["stage_ids"]) for pair in second["pending_pairs"]] == [
        ["sA", "sB"],
        ["sA", "sC"],
        ["sB", "sC"],
    ]


def test_api_stage_limit_and_unknown_scenario(client):
    _configure(client, "A", [920, 5400, 6310], {"iA": [920]})

    too_few = client.post(
        "/api/rehearsals/plan", json={"stages": [{"stage_id": "s1"}]}
    )
    assert too_few.status_code == 422

    too_many = client.post(
        "/api/rehearsals/plan",
        json={
            "stages": [{"stage_id": f"s{index}"} for index in range(6)]
        },
    )
    assert too_many.status_code == 422

    bad_scenario = client.post(
        "/api/rehearsals/plan",
        json={
            "stages": [
                {"stage_id": "s1", "scenario": "missing"},
                {"stage_id": "s2"},
            ]
        },
    )
    assert bad_scenario.status_code == 422
    assert bad_scenario.json()["error"] == "scenario_not_found"

    bad_version = client.post(
        "/api/rehearsals/plan",
        json={
            "stages": [
                {"stage_id": "s1", "version": 9999},
                {"stage_id": "s2"},
            ]
        },
    )
    assert bad_version.status_code == 404
    assert bad_version.json()["error"] == "version_not_found"


def test_api_duplicate_stage_rejected(client):
    _configure(client, "A", [920, 5400, 6310], {})
    response = client.post(
        "/api/rehearsals/plan",
        json={"stages": [{"stage_id": "s1"}, {"stage_id": "s1"}]},
    )
    assert response.status_code == 422
    assert response.json()["error"] == "duplicate_stage"


def test_api_without_configuration_returns_conflict(client):
    response = client.post(
        "/api/rehearsals/plan",
        json={"stages": [{"stage_id": "s1"}, {"stage_id": "s2"}]},
    )
    assert response.status_code == 409
    assert response.json()["error"] == "no_configuration"


def test_api_completed_round_detail_inherits_stage_settings(client):
    stage_a = _configure(client, "A", [920, 5400, 6310], {"iA": [920]})
    stage_b = _configure(client, "B", [7980, 8390, 8710], {})

    body = {
        "stages": [
            {
                "stage_id": "sA",
                "version": stage_a["effective_version"],
                "scenario": "iA",
            },
            {"stage_id": "sB", "version": stage_b["effective_version"]},
        ],
        "completed_rounds": [
            {
                "stage_ids": ["sA", "sB"],
                # Version/scenario omitted: inherit what the stage declares.
                "stages": [{"stage_id": "sA"}, {"stage_id": "sB"}],
            },
            {
                "stage_ids": ["sA", "sB"],
                # Explicit null scenario means normal state, which does not
                # match sA's iA transmit frequencies.
                "stages": [
                    {"stage_id": "sA", "scenario": None},
                    {"stage_id": "sB"},
                ],
            },
        ],
    }
    response = client.post("/api/rehearsals/plan", json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    # The inherited first round already marks the pair as tested.
    assert result["tested_pairs"] == [
        {"stage_ids": ["sA", "sB"], "reported_in_round": 1}
    ]
    assert result["reported_rounds"][1]["frequency_mismatch_pairs"] == [
        ["sA", "sB"]
    ]
    assert result["minimum_additional_rounds"] == 0
    assert result["new_rounds"] == []


def test_api_tested_pair_does_not_need_a_round_even_if_now_conflicting(client):
    stage_a = _configure(client, "A", [920, 5400, 6310], {})
    # A second stage with identical mains cannot be opened together with A.
    stage_b = _configure(client, "B", [920, 5400, 6310], {})

    stages = [
        {"stage_id": "sA", "version": stage_a["effective_version"]},
        {"stage_id": "sB", "version": stage_b["effective_version"]},
    ]
    without_report = client.post(
        "/api/rehearsals/plan", json={"stages": stages}
    ).json()
    assert without_report["status"] == "infeasible"
    assert {item["stage_id"] for item in without_report["conflict_stages"]} == {
        "sA",
        "sB",
    }

    with_report = client.post(
        "/api/rehearsals/plan",
        json={
            "stages": stages,
            "completed_rounds": [{"stage_ids": ["sA", "sB"]}],
        },
    ).json()
    assert with_report["status"] == "feasible"
    assert with_report["minimum_additional_rounds"] == 0
    assert with_report["pending_pairs"] == []
