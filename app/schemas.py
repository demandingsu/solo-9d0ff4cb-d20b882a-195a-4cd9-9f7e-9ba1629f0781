"""Pydantic request/response schemas and Swagger examples."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator


def _as_int_list(value: Any) -> Any:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [int(value)]
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("[") and text.endswith("]"):
            import json

            return json.loads(text)
        return [int(part.strip()) for part in text.split(",") if part.strip()]
    return value


class MicIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    mic_id: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "mic_id", "id", "microphone_id", "麦ID", "麦编号", "编号"
        ),
        description="麦的稳定 ID；省略时按位置生成 m1..m6。",
    )
    name: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "name", "mic_name", "label", "名称", "麦名"
        ),
    )
    main_frequency: int = Field(
        validation_alias=AliasChoices(
            "main_frequency",
            "main_freq",
            "main",
            "frequency",
            "primary_frequency",
            "tx_frequency",
            "主频",
            "主频点",
        ),
        description="主频，所有频点使用同一单位的整数。",
    )
    backup_candidates: list[int] = Field(
        min_length=1,
        max_length=4,
        validation_alias=AliasChoices(
            "backup_candidates",
            "backup_frequencies",
            "backup_freqs",
            "candidates",
            "backups",
            "备频候选",
            "备频",
            "候选频点",
        ),
        description="1～4 个备频候选。",
    )
    installed_backup: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices(
            "installed_backup",
            "registered_backup",
            "written_backup",
            "prestored_backup",
            "已写备频",
            "登记备频",
        ),
        description="可选：内联登记已写入该麦的备频；后续重配强制沿用。",
    )

    @field_validator("mic_id", mode="before")
    @classmethod
    def stringify_id(cls, value: Any) -> Any:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("backup_candidates", mode="before")
    @classmethod
    def wrap_candidates(cls, value: Any) -> Any:
        return _as_int_list(value)


class InterferenceIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    interference_id: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "interference_id", "id", "scenario_id", "干扰ID", "编号"
        ),
    )
    name: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "name", "label", "scenario_name", "type", "名称", "干扰名称"
        ),
    )
    occupied_frequencies: list[int] = Field(
        default_factory=list,
        validation_alias=AliasChoices(
            "occupied_frequencies",
            "frequencies",
            "blocked_frequencies",
            "occupied",
            "blocked",
            "freqs",
            "占用频点",
            "频点",
        ),
        description="该干扰情形占用的频点。",
    )

    @field_validator("interference_id", mode="before")
    @classmethod
    def stringify_id(cls, value: Any) -> Any:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("occupied_frequencies", mode="before")
    @classmethod
    def wrap_frequencies(cls, value: Any) -> Any:
        return _as_int_list(value)


class ConfigurationIn(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        extra="ignore",
        json_schema_extra={
            "example": {
                "name": "晚会现场配频",
                "mics": [
                    {
                        "mic_id": "m1",
                        "name": "主持",
                        "main_frequency": 480,
                        "backup_candidates": [490, 500, 510],
                    },
                    {
                        "mic_id": "m2",
                        "name": "独唱",
                        "main_frequency": 520,
                        "backup_candidates": [528, 536],
                    },
                ],
                "interferences": [
                    {
                        "interference_id": "wifi-a",
                        "name": "Wi-Fi A",
                        "occupied_frequencies": [480, 490],
                    }
                ],
            }
        },
    )

    name: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "name", "setup_name", "title", "名称", "场景名称"
        ),
    )
    reset_registrations: bool = Field(
        default=False,
        description="为 true 时先清空旧的已写备频登记，再保存本套设置。",
    )
    mics: list[MicIn] = Field(
        default_factory=list,
        max_length=6,
        validation_alias=AliasChoices(
            "mics",
            "microphones",
            "mic_list",
            "microphone_list",
            "麦",
            "麦克风",
        ),
    )
    interferences: list[InterferenceIn] = Field(
        default_factory=list,
        max_length=8,
        validation_alias=AliasChoices(
            "interferences",
            "interference_list",
            "scenarios",
            "jammers",
            "干扰",
            "干扰清单",
        ),
    )


class InterferenceUpdate(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        extra="ignore",
        json_schema_extra={
            "example": {
                "interferences": [
                    {
                        "interference_id": "wifi-a",
                        "name": "Wi-Fi A",
                        "occupied_frequencies": [480, 490, 500],
                    },
                    {
                        "interference_id": "led",
                        "name": "LED 墙",
                        "occupied_frequencies": [520, 528],
                    },
                ]
            }
        },
    )

    interferences: list[InterferenceIn] = Field(
        max_length=8,
        validation_alias=AliasChoices(
            "interferences", "items", "scenarios", "interference_list"
        ),
    )


class RegistrationItem(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    mic_id: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "mic_id", "id", "microphone_id", "麦ID", "编号"
        ),
    )
    mic_index: Optional[int] = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("mic_index", "index", "数组下标"),
    )
    mic_number: Optional[int] = Field(
        default=None,
        ge=1,
        validation_alias=AliasChoices("mic_number", "number", "麦号"),
    )
    backup_frequency: int = Field(
        validation_alias=AliasChoices(
            "backup_frequency",
            "frequency",
            "installed_backup",
            "backup",
            "备频",
            "频点",
        )
    )

    @field_validator("mic_id", mode="before")
    @classmethod
    def stringify_id(cls, value: Any) -> Any:
        if value is None:
            return None
        return str(value).strip() or None


class RegistrationIn(BaseModel):
    """Single registration or batch wrapper accepted by one endpoint."""

    model_config = ConfigDict(
        populate_by_name=True,
        extra="ignore",
        json_schema_extra={
            "example": {"mic_id": "m1", "backup_frequency": 500},
            "examples": [
                {"mic_id": "m1", "backup_frequency": 500},
                {
                    "registrations": [
                        {"mic_id": "m1", "backup_frequency": 500},
                        {"mic_index": 1, "backup_frequency": 536},
                    ]
                },
            ],
        },
    )

    mic_id: Optional[str] = Field(
        default=None, validation_alias=AliasChoices("mic_id", "id")
    )
    mic_index: Optional[int] = Field(default=None, ge=0)
    mic_number: Optional[int] = Field(default=None, ge=1)
    backup_frequency: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices(
            "backup_frequency", "frequency", "installed_backup", "backup"
        ),
    )
    registrations: Optional[list[RegistrationItem]] = None
    assignments: Optional[list[RegistrationItem]] = None

    def items(self) -> list[RegistrationItem]:
        batch = self.registrations or self.assignments
        if batch is not None:
            return batch
        if self.backup_frequency is None:
            raise ValueError(
                "backup_frequency is required for a single registration"
            )
        return [
            RegistrationItem(
                mic_id=self.mic_id,
                mic_index=self.mic_index,
                mic_number=self.mic_number,
                backup_frequency=self.backup_frequency,
            )
        ]


class PathRegistrationIn(BaseModel):
    backup_frequency: int = Field(
        validation_alias=AliasChoices(
            "backup_frequency", "frequency", "installed_backup", "backup"
        )
    )


class RehearsalStageIn(BaseModel):
    """One stage taking part in a dress-rehearsal plan."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    stage_id: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "stage_id", "id", "stage", "舞台ID", "舞台编号", "舞台"
        ),
        description="舞台的稳定 ID；省略时按位置生成 s1..s5。",
    )
    name: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "name", "stage_name", "label", "名称", "舞台名"
        ),
    )
    version: Optional[int] = Field(
        default=None,
        ge=1,
        validation_alias=AliasChoices(
            "version", "effective_version", "config_version", "版本", "版本号"
        ),
        description="该舞台使用的配频版本号；省略时使用当前生效版本。",
    )
    scenario: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "scenario",
            "interference",
            "interference_id",
            "situation",
            "情形",
            "干扰情形",
        ),
        description=(
            "干扰情形 ID；省略或填 normal/main/平时时使用主频，"
            "否则用该情形下的发射频点。"
        ),
    )

    @field_validator("stage_id", "scenario", mode="before")
    @classmethod
    def normalise_optional_text(cls, value: Any) -> Any:
        if value is None:
            return None
        text = str(value).strip()
        return text or None


class RehearsalRoundStageIn(BaseModel):
    """A stage as it appeared in an already-passed round."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    stage_id: str = Field(
        validation_alias=AliasChoices(
            "stage_id", "id", "stage", "舞台ID", "舞台编号", "舞台"
        )
    )
    version: Optional[int] = Field(
        default=None,
        ge=1,
        validation_alias=AliasChoices(
            "version", "effective_version", "版本", "版本号"
        ),
    )
    scenario: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "scenario", "interference", "interference_id", "情形", "干扰情形"
        ),
    )

    @field_validator("stage_id", mode="before")
    @classmethod
    def stringify_stage_id(cls, value: Any) -> Any:
        return str(value).strip()

    @field_validator("scenario", mode="before")
    @classmethod
    def normalise_scenario(cls, value: Any) -> Any:
        if value is None:
            return None
        text = str(value).strip()
        return text or None


class RehearsalRoundIn(BaseModel):
    """An already-passed round used to mark pairs as tested."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    stage_ids: list[str] = Field(
        min_length=2,
        validation_alias=AliasChoices(
            "stage_ids", "stage_id_list", "round_stage_ids", "舞台列表"
        ),
        description="该轮同开的舞台 ID 列表。",
    )
    stages: Optional[list[RehearsalRoundStageIn]] = Field(
        default=None,
        validation_alias=AliasChoices(
            "stages", "stage_details", "details", "舞台详情"
        ),
        description=(
            "可选：各舞台当时的版本和情形。给出后会核对麦号与发射频点"
            "是否与本次一致；一致才计为已试。"
        ),
    )

    @field_validator("stage_ids", mode="before")
    @classmethod
    def stringify_stage_ids(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


class RehearsalIn(BaseModel):
    """Request body for the dress-rehearsal planning endpoint."""

    model_config = ConfigDict(
        populate_by_name=True,
        extra="ignore",
        json_schema_extra={
            "example": {
                "name": "开场联排",
                "stages": [
                    {
                        "stage_id": "s1",
                        "name": "主舞台",
                        "version": 3,
                        "scenario": "wifi-a",
                    },
                    {
                        "stage_id": "s2",
                        "name": "副舞台",
                        "version": 4,
                    },
                    {
                        "stage_id": "s3",
                        "name": "侧舞台",
                    },
                ],
                "completed_rounds": [
                    {
                        "stage_ids": ["s1", "s2"],
                        "stages": [
                            {"stage_id": "s1", "version": 3, "scenario": "wifi-a"},
                            {"stage_id": "s2", "version": 4},
                        ],
                    }
                ],
            }
        },
    )

    name: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("name", "title", "名称", "联排名"),
    )
    stages: list[RehearsalStageIn] = Field(
        min_length=2,
        max_length=5,
        validation_alias=AliasChoices(
            "stages", "stage_list", "venues", "舞台", "舞台列表"
        ),
        description="2～5 个舞台。",
    )
    completed_rounds: list[RehearsalRoundIn] = Field(
        default_factory=list,
        max_length=100,
        validation_alias=AliasChoices(
            "completed_rounds",
            "passed_rounds",
            "done_rounds",
            "已通过轮次",
            "已完成轮次",
        ),
        description="可选：已通过的轮次及其各舞台当时的版本和情形。",
    )
