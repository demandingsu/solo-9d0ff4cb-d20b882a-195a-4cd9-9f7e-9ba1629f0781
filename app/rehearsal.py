"""Dress-rehearsal (联排) planning.

The module is deliberately independent from FastAPI and SQLite. It receives
already-resolved stage plans and answers two questions:

1. Which stage pairs have not yet been on air together with exactly the
   current microphone numbers and transmit frequencies?
2. What is the minimum number of additional rounds that covers every
   remaining pair, given that all microphones in a round are checked together
   for duplicate frequencies and ``2a-b`` intermodulation?

A round is a non-empty set of stages whose microphones are all live at the
same time. Two stages count as tested when they appear in the same round and
each stage's microphone numbers and their transmit frequencies match the
current plan.

The service accepts 2-5 stages per request, so the minimum-round search is an
exact enumeration over the at most 32 stage subsets.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any, Iterable, Mapping, Sequence

from .solver import find_frequency_violations

# Values accepted for "use the normal main frequencies".
_NORMAL_SCENARIO_NAMES = {
    "",
    "normal",
    "main",
    "none",
    "primary",
    "平时",
    "主频",
    "平时主频",
    "常态",
}

_VERSION_KEYS = ("version", "effective_version")


class RehearsalPlanError(Exception):
    """A request-level problem with a stage plan or scenario."""

    def __init__(self, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def normalise_scenario(value: Any) -> str | None:
    """Return ``None`` for normal state, otherwise the scenario identifier."""

    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in _NORMAL_SCENARIO_NAMES:
        return None
    return text


def record_version(version_record: Mapping[str, Any]) -> int:
    for key in _VERSION_KEYS:
        if version_record.get(key) is not None:
            return int(version_record[key])
    raise RehearsalPlanError(
        "version_missing",
        "配频版本记录缺少版本号。",
        {"record_keys": sorted(version_record)},
    )


def build_stage_plan(
    stage_id: str,
    stage_name: str | None,
    version_record: Mapping[str, Any],
    scenario: Any,
) -> dict[str, Any]:
    """Resolve one stage to its live microphone frequencies.

    ``version_record`` must contain ``version`` (or ``effective_version``),
    ``configuration`` and, when a scenario is requested, a feasible
    ``switch_table`` as produced by the existing allocation solver.

    Normal state uses main frequencies. A scenario uses the solver's active
    frequencies for that interference, i.e. the backup frequency exactly for
    the microphones whose main frequency is occupied.
    """

    configuration = version_record.get("configuration") or {}
    mics = configuration.get("mics") or []
    version = record_version(version_record)
    if not mics:
        raise RehearsalPlanError(
            "stage_not_configured",
            f"舞台 {stage_id} 引用的版本 {version} 没有麦配置。",
            {"stage_id": stage_id, "version": version},
        )
    if not version_record.get("feasible"):
        raise RehearsalPlanError(
            "version_infeasible",
            (
                f"舞台 {stage_id} 引用的版本 {version} 无解，"
                "请换一个有解的配频版本。"
            ),
            {"stage_id": stage_id, "version": version},
        )

    scenario_id = normalise_scenario(scenario)
    mic_by_id = {str(mic["mic_id"]): mic for mic in mics}

    if scenario_id is None:
        scenario_name = "平时主频"
        occupied: list[int] = []
        frequencies: dict[str, tuple[int, str]] = {
            str(mic["mic_id"]): (int(mic["main_frequency"]), "main")
            for mic in mics
        }
    else:
        if not version_record.get("feasible") or not version_record.get(
            "switch_table"
        ):
            raise RehearsalPlanError(
                "version_infeasible",
                (
                    f"舞台 {stage_id} 引用的版本 {version} 无解，"
                    "无法按干扰情形取发射频点。"
                ),
                {"stage_id": stage_id, "version": version},
            )
        row = next(
            (
                item
                for item in version_record["switch_table"]
                if str(item.get("interference_id")) == scenario_id
                or str(item.get("name") or "") == scenario_id
            ),
            None,
        )
        if row is None:
            available = [
                str(item.get("interference_id"))
                for item in version_record["switch_table"]
            ]
            raise RehearsalPlanError(
                "scenario_not_found",
                (
                    f"舞台 {stage_id} 引用的干扰情形 {scenario_id} "
                    f"不在版本 {version} 中。"
                ),
                {
                    "stage_id": stage_id,
                    "version": version,
                    "scenario": scenario_id,
                    "available_scenarios": available,
                },
            )
        scenario_name = row.get("name") or scenario_id
        occupied = [int(value) for value in row.get("occupied_frequencies") or []]
        frequencies = {}
        for active in row.get("active_frequencies") or []:
            mic_id = str(active["mic_id"])
            frequencies[mic_id] = (
                int(active["frequency"]),
                str(active.get("source") or "main"),
            )
        missing = [mic_id for mic_id in mic_by_id if mic_id not in frequencies]
        if missing:
            raise RehearsalPlanError(
                "scenario_incomplete",
                (
                    f"舞台 {stage_id} 的版本 {version} 在情形 {scenario_id} "
                    f"下缺少麦 {', '.join(missing)} 的发射频点。"
                ),
                {"stage_id": stage_id, "version": version, "mic_ids": missing},
            )

    mics_out: list[dict[str, Any]] = []
    for mic in mics:
        mic_id = str(mic["mic_id"])
        frequency, source = frequencies[mic_id]
        mics_out.append(
            {
                "mic_id": mic_id,
                "mic_number": int(mic.get("position", 0)) + 1,
                "name": mic.get("name"),
                "frequency": frequency,
                "source": source,
            }
        )

    return {
        "stage_id": stage_id,
        "stage_name": stage_name,
        "version": version,
        "scenario": scenario_id,
        "scenario_name": scenario_name,
        "occupied_frequencies": sorted(occupied),
        "mics": mics_out,
    }


def mic_signature(stage_plan: Mapping[str, Any]) -> list[list[int]]:
    """The exact identity a pair must share to count as already tested.

    Microphone numbers are compared within the stage; frequencies are the
    actual transmit frequencies for the chosen scenario.
    """

    return sorted(
        [int(mic["mic_number"]), int(mic["frequency"])]
        for mic in stage_plan["mics"]
    )


def pair_key(stage_a: str, stage_b: str) -> str:
    return "|".join(sorted((stage_a, stage_b)))


def _stage_label(plan: Mapping[str, Any]) -> str:
    name = plan.get("stage_name")
    return f"{name}（{plan['stage_id']}）" if name else str(plan["stage_id"])


def _merge_plan(plans: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Flatten microphones from several stage plans for a combined check."""

    merged: list[dict[str, Any]] = []
    for plan in plans:
        for mic in plan["mics"]:
            merged.append(
                {
                    "stage_id": plan["stage_id"],
                    "mic_id": mic["mic_id"],
                    "mic_number": mic["mic_number"],
                    "frequency": int(mic["frequency"]),
                }
            )
    return merged


def _global_key(mic: Mapping[str, Any]) -> str:
    # Two stages may both call a microphone "m1"; the checker needs unique
    # identifiers, so qualify every mic with its stage.
    return f"{mic['stage_id']}::{mic['mic_id']}"


def _mic_reference(mic: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "stage_id": mic["stage_id"],
        "mic_id": mic["mic_id"],
        "mic_number": mic["mic_number"],
        "frequency": mic["frequency"],
    }


def check_round(plans: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Check duplicate frequencies and 2a-b across every live microphone.

    The same rules as the allocation solver are used, including ordered
    ``2*f_i - f_j == f_k`` triples whose three microphones may come from
    three different stages.
    """

    merged = _merge_plan(plans)
    by_key = {_global_key(mic): mic for mic in merged}
    keys = list(by_key)
    frequencies = [by_key[key]["frequency"] for key in keys]
    violations = find_frequency_violations(keys, frequencies)

    conflicts: list[dict[str, Any]] = []
    for violation in violations:
        ref_keys = violation.get("mic_ids")
        if ref_keys is None:
            ref_keys = [violation.get("mic_id")]
        mic_refs = [
            _mic_reference(by_key[key]) for key in ref_keys if key in by_key
        ]
        conflict: dict[str, Any] = {
            "code": violation["code"],
            "mic_refs": mic_refs,
            "stage_ids": sorted({ref["stage_id"] for ref in mic_refs}),
        }
        for field in (
            "frequency",
            "a",
            "b",
            "third_frequency",
            "forbidden_value",
            "equation",
        ):
            if field in violation:
                conflict[field] = violation[field]
        conflicts.append(conflict)

    return {
        "valid": not conflicts,
        "conflicts": conflicts,
    }


def _pair_failure(
    plan_a: Mapping[str, Any], plan_b: Mapping[str, Any]
) -> dict[str, Any]:
    result = check_round([plan_a, plan_b])
    stage_ids = sorted((plan_a["stage_id"], plan_b["stage_id"]))
    mic_refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for conflict in result["conflicts"]:
        for ref in conflict["mic_refs"]:
            marker = (ref["stage_id"], ref["mic_id"])
            if marker not in seen:
                seen.add(marker)
                mic_refs.append(ref)
    return {
        "stage_ids": stage_ids,
        "conflicts": result["conflicts"],
        "stage_ids_involved": sorted({ref["stage_id"] for ref in mic_refs}),
        "mic_refs": mic_refs,
    }


def plan_rehearsal(
    stage_plans: Sequence[Mapping[str, Any]],
    reported_rounds: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Plan the fewest additional rounds covering every stage pair.

    ``reported_rounds`` are already-passed rounds. Each item supplies
    ``stage_ids`` and optionally ``stages`` (``stage_id`` plus the
    ``mic_signature`` resolved from that round's version and scenario).
    When a stage has no supplied details its report is trusted.
    """

    plans = list(stage_plans)
    stage_ids = [str(plan["stage_id"]) for plan in plans]
    by_stage = {str(plan["stage_id"]): plan for plan in plans}
    if len(by_stage) != len(plans):
        duplicates = sorted(
            {stage_id for stage_id in stage_ids if stage_ids.count(stage_id) > 1}
        )
        raise RehearsalPlanError(
            "duplicate_stage",
            f"同一舞台提交了多次：{', '.join(duplicates)}",
            {"stage_ids": duplicates},
        )

    order = {stage_id: index for index, stage_id in enumerate(stage_ids)}
    labels = {stage_id: _stage_label(plan) for stage_id, plan in by_stage.items()}
    signatures = {stage_id: mic_signature(plan) for stage_id, plan in by_stage.items()}

    reported_pairs: dict[str, dict[str, Any]] = {}
    round_reports: list[dict[str, Any]] = []
    for index, item in enumerate(reported_rounds):
        ids = [str(stage_id) for stage_id in item.get("stage_ids") or []]
        unknown = [stage_id for stage_id in ids if stage_id not in by_stage]
        if unknown:
            raise RehearsalPlanError(
                "unknown_stage_in_round",
                f"已通过轮次引用了未提交的舞台：{', '.join(unknown)}",
                {"round": index + 1, "unknown_stage_ids": unknown},
            )
        if len(set(ids)) != len(ids):
            raise RehearsalPlanError(
                "duplicate_stage_in_round",
                f"已通过轮次 {index + 1} 重复列出了同一舞台。",
                {"round": index + 1, "stage_ids": ids},
            )
        details = {
            str(detail.get("stage_id")): detail
            for detail in (item.get("stages") or [])
        }
        unknown_details = [
            stage_id for stage_id in details if stage_id not in ids
        ]
        if unknown_details:
            raise RehearsalPlanError(
                "detail_stage_not_in_round",
                (
                    f"已通过轮次 {index + 1} 的舞台详情引用了该轮未列出的舞台："
                    f"{', '.join(unknown_details)}"
                ),
                {"round": index + 1, "unknown_stage_ids": unknown_details},
            )
        passed: list[str] = []
        mismatched: list[dict[str, Any]] = []
        for stage_a, stage_b in combinations(ids, 2):
            key = pair_key(stage_a, stage_b)
            if _signatures_match(
                signatures[stage_a], signatures[stage_b],
                details, stage_a, stage_b,
            ):
                reported_pairs[key] = {
                    "stage_ids": sorted((stage_a, stage_b)),
                    "reported_in_round": index + 1,
                }
                passed.append(key)
            else:
                mismatched.append(sorted((stage_a, stage_b)))
        round_reports.append(
            {
                "round": index + 1,
                "stage_ids": ids,
                "stage_labels": [labels[stage_id] for stage_id in ids],
                "valid_pairs": passed,
                "frequency_mismatch_pairs": mismatched,
            }
        )

    all_pairs = [
        (first, second) for first, second in combinations(sorted(by_stage), 2)
    ]
    tested_pairs: list[dict[str, Any]] = []
    pending_pairs: list[dict[str, Any]] = []
    for first, second in all_pairs:
        key = pair_key(first, second)
        if key in reported_pairs:
            tested_pairs.append(reported_pairs[key])
        else:
            pending_pairs.append(
                {
                    "stage_ids": [first, second],
                    "stage_labels": [labels[first], labels[second]],
                }
            )

    # Compatibility for scheduling a *new* round only depends on the current
    # frequencies, not on whether the pair was reported as already tested.
    pair_failures: dict[str, dict[str, Any]] = {}
    for first, second in all_pairs:
        key = pair_key(first, second)
        failure = _pair_failure(by_stage[first], by_stage[second])
        if failure["conflicts"]:
            pair_failures[key] = failure

    impossible: list[dict[str, Any]] = []
    for pair in pending_pairs:
        key = pair_key(*pair["stage_ids"])
        if key in pair_failures:
            impossible.append({**pair, **pair_failures[key]})

    if impossible:
        conflict_stages = sorted(
            {stage_id for item in impossible for stage_id in item["stage_ids_involved"]},
            key=lambda stage_id: order.get(stage_id, 0),
        )
        conflict_mics: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for item in impossible:
            for ref in item["mic_refs"]:
                marker = (ref["stage_id"], ref["mic_id"])
                if marker not in seen:
                    seen.add(marker)
                    conflict_mics.append(ref)
        return {
            "status": "infeasible",
            "feasible": False,
            "message": (
                "待补试的舞台对无法同开：所列舞台与麦号在当前配频下会"
                "重频或产生 2a-b 互调，请先换频，或在已通过轮次中补齐记录。"
            ),
            "stage_count": len(plans),
            "pair_count": len(all_pairs),
            "reported_rounds": round_reports,
            "tested_pairs": tested_pairs,
            "pending_pairs": pending_pairs,
            "impossible_pairs": impossible,
            "conflict_stages": [
                {"stage_id": stage_id, "label": labels[stage_id]}
                for stage_id in conflict_stages
            ],
            "conflict_mics": conflict_mics,
            "new_rounds": None,
            "minimum_additional_rounds": None,
            "unresolved_pairs": None,
        }

    # Enumerate every valid round covering at least one pending pair. With at
    # most 5 stages there are at most 26 such subsets, so exact search is
    # cheap and deterministic.
    pending_keys = {pair_key(*pair["stage_ids"]) for pair in pending_pairs}
    candidate_rounds: list[dict[str, Any]] = []
    for size in range(2, len(plans) + 1):
        for group in combinations(stage_ids, size):
            covers = {
                pair_key(first, second)
                for first, second in combinations(group, 2)
                if pair_key(first, second) in pending_keys
            }
            if not covers:
                continue
            if not check_round([by_stage[stage_id] for stage_id in group])["valid"]:
                continue
            candidate_rounds.append(
                {"stage_ids": list(group), "covers": covers}
            )

    chosen = _minimum_cover(candidate_rounds, pending_keys, order)

    rounds_out: list[dict[str, Any]] = []
    for index, candidate in enumerate(chosen or []):
        group = candidate["stage_ids"]
        rounds_out.append(
            {
                "round": index + 1,
                "stage_ids": group,
                "stage_labels": [labels[stage_id] for stage_id in group],
                "microphones": _merge_plan(
                    [by_stage[stage_id] for stage_id in group]
                ),
                "pairs_covered": sorted(candidate["covers"]),
                "valid": True,
                "conflicts": [],
            }
        )

    covered = set().union(*(candidate["covers"] for candidate in chosen or []))
    unresolved = sorted(pending_keys - covered)
    return {
        "status": "feasible",
        "feasible": True,
        "message": (
            "已给出补齐其余舞台对所需的最少轮次。"
            if rounds_out
            else "所有舞台对均已试过，无需补试轮次。"
        ),
        "stage_count": len(plans),
        "pair_count": len(all_pairs),
        "reported_rounds": round_reports,
        "tested_pairs": tested_pairs,
        "pending_pairs": pending_pairs,
        "impossible_pairs": [],
        "conflict_stages": [],
        "conflict_mics": [],
        "new_rounds": rounds_out,
        "minimum_additional_rounds": len(rounds_out),
        "unresolved_pairs": unresolved,
    }


def _minimum_cover(
    candidate_rounds: Sequence[Mapping[str, Any]],
    pending_keys: set[str],
    order: Mapping[str, int],
) -> list[Mapping[str, Any]] | None:
    """Exact minimum set cover by exhaustive branch-and-bound."""

    if not pending_keys:
        return []

    def round_sort_key(item: Mapping[str, Any]):
        return (
            -len(item["covers"]),
            len(item["stage_ids"]),
            sorted(order[stage_id] for stage_id in item["stage_ids"]),
        )

    ranked = sorted(candidate_rounds, key=round_sort_key)
    best: list[Mapping[str, Any]] | None = None

    def search(remaining: set[str], chosen: list[Mapping[str, Any]]) -> None:
        nonlocal best
        if not remaining:
            if best is None or len(chosen) < len(best):
                best = list(chosen)
            return
        if best is not None and len(chosen) + 1 >= len(best):
            return

        pivot = min(remaining)
        for candidate in ranked:
            if pivot not in candidate["covers"]:
                continue
            new_remaining = remaining - set(candidate["covers"])
            if new_remaining == remaining:
                continue
            search(new_remaining, chosen + [candidate])

    search(set(pending_keys), [])
    return best


def _signatures_match(
    signature_a: Sequence[Sequence[int]],
    signature_b: Sequence[Sequence[int]],
    details: Mapping[str, Mapping[str, Any]],
    stage_a: str,
    stage_b: str,
) -> bool:
    """Check a reported pair against optional per-stage version/scenario data.

    When a stage has no supplied details, the report is trusted as passing.
    When details are supplied, microphone numbers and transmit frequencies
    must match the current plan exactly.
    """

    for stage_id, signature in ((stage_a, signature_a), (stage_b, signature_b)):
        detail = details.get(stage_id)
        if detail is None:
            continue
        expected = detail.get("mic_signature")
        if expected is None:
            continue
        try:
            expected_normalised = sorted(
                [int(item[0]), int(item[1])] for item in expected
            )
        except (TypeError, ValueError, IndexError):
            return False
        if expected_normalised != [list(item) for item in signature]:
            return False
    return True
