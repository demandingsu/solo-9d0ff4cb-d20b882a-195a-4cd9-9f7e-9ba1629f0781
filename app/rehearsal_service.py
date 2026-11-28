"""Service layer joining stored versions with rehearsal planning."""

from __future__ import annotations

from typing import Any, Mapping

from . import storage
from .rehearsal import (
    RehearsalPlanError,
    build_stage_plan,
    mic_signature,
    plan_rehearsal,
)


def _resolve_version(
    db_path: str,
    version: int | None,
    *,
    stage_id: str,
) -> Mapping[str, Any]:
    if version is None:
        current = storage.current_version_number(db_path)
        if current is None:
            raise storage.ApiError(
                409,
                "no_configuration",
                "尚未录入配频设置；请先调用 /api/configuration。",
            )
        version = current

    record = storage.get_version_record(db_path, version)
    if record is None:
        raise storage.ApiError(
            404,
            "version_not_found",
            f"舞台 {stage_id} 引用的版本 {version} 不存在。",
            {"stage_id": stage_id, "version": version},
        )
    return record


def _build_plan(
    db_path: str,
    stage_id: str,
    stage_name: str | None,
    version: int | None,
    scenario: str | None,
) -> dict[str, Any]:
    record = _resolve_version(db_path, version, stage_id=stage_id)
    try:
        return build_stage_plan(stage_id, stage_name, record, scenario)
    except RehearsalPlanError as exc:
        raise storage.ApiError(
            422, exc.code, exc.message, exc.details
        ) from exc


def plan_rehearsal_request(db_path: str, payload: Any) -> dict[str, Any]:
    """Resolve 2-5 stages and plan the fewest additional rounds."""

    raw_stages = list(payload.stages)
    stage_ids: list[str] = []
    for index, stage in enumerate(raw_stages):
        stage_id = stage.stage_id or f"s{index + 1}"
        stage_ids.append(stage_id)
    duplicates = sorted(
        {stage_id for stage_id in stage_ids if stage_ids.count(stage_id) > 1}
    )
    if duplicates:
        raise storage.ApiError(
            422,
            "duplicate_stage",
            f"同一舞台提交了多次：{', '.join(duplicates)}",
            {"stage_ids": duplicates},
        )

    plans = []
    for stage_id, stage in zip(stage_ids, raw_stages):
        plans.append(
            _build_plan(
                db_path,
                stage_id,
                stage.name,
                stage.version,
                stage.scenario,
            )
        )
    plan_by_stage = {plan["stage_id"]: plan for plan in plans}

    reported: list[dict[str, Any]] = []
    for index, round_item in enumerate(payload.completed_rounds):
        round_stage_ids = [str(stage_id) for stage_id in round_item.stage_ids]
        detail_by_stage = {
            str(detail.stage_id): detail for detail in (round_item.stages or [])
        }
        extra = sorted(set(detail_by_stage) - set(round_stage_ids))
        if extra:
            raise storage.ApiError(
                422,
                "detail_stage_not_in_round",
                (
                    f"已通过轮次 {index + 1} 的舞台详情引用了该轮未列出的"
                    f"舞台：{', '.join(extra)}"
                ),
                {"round": index + 1, "unknown_stage_ids": extra},
            )
        resolved_details: list[dict[str, Any]] = []
        for stage_id in round_stage_ids:
            detail = detail_by_stage.get(stage_id)
            if detail is None:
                continue
            # A detail may omit version/scenario; then reuse what this stage
            # declares for the current plan. An explicit JSON null scenario
            # means the normal (main-frequency) state.
            current_plan = plan_by_stage.get(stage_id)
            version = detail.version
            if version is None and current_plan is not None:
                version = current_plan["version"]
            if "scenario" in detail.model_fields_set:
                scenario = detail.scenario
            elif current_plan is not None:
                scenario = current_plan["scenario"]
            else:
                scenario = detail.scenario
            plan = _build_plan(
                db_path,
                stage_id,
                None,
                version,
                scenario,
            )
            resolved_details.append(
                {
                    "stage_id": stage_id,
                    "mic_signature": mic_signature(plan),
                    "version": plan["version"],
                    "scenario": plan["scenario"],
                }
            )
        reported.append(
            {
                "round": index + 1,
                "stage_ids": round_stage_ids,
                "stages": resolved_details,
            }
        )

    try:
        result = plan_rehearsal(plans, reported)
    except RehearsalPlanError as exc:
        raise storage.ApiError(
            422, exc.code, exc.message, exc.details
        ) from exc

    result["name"] = payload.name
    result["stages"] = [
        {
            "stage_id": plan["stage_id"],
            "name": plan["stage_name"],
            "version": plan["version"],
            "scenario": plan["scenario"],
            "scenario_name": plan["scenario_name"],
            "mics": plan["mics"],
        }
        for plan in plans
    ]
    return result
