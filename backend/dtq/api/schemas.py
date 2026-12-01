"""Request models of the public API (responses are plain JSON documents described in API_CONTRACTS.md)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

NAMESPACE_PATTERN = r"^[a-z][a-z0-9_-]{0,31}$"


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)
    priority: int = Field(0, ge=-10, le=10)
    max_attempts: int = Field(3, ge=1, le=10)
    timeout_seconds: int | None = Field(None, ge=1, le=3600)
    namespace: str = Field("default", pattern=NAMESPACE_PATTERN)
    idempotency_key: str | None = Field(None, min_length=1, max_length=200)


class BatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)
    priority: int = Field(0, ge=-10, le=10)
    max_attempts: int = Field(3, ge=1, le=10)
    timeout_seconds: int | None = Field(None, ge=1, le=3600)


class BatchCreate(BaseModel):
    """Either explicit ``tasks`` or a ``template`` repeated ``count`` times (with ``vary_seed``)."""

    model_config = ConfigDict(extra="forbid")

    tasks: list[BatchItem] | None = None
    template: BatchItem | None = None
    count: int | None = Field(None, ge=1, le=10000)
    vary_seed: bool = False
    namespace: str = Field("default", pattern=NAMESPACE_PATTERN)

    @model_validator(mode="after")
    def _one_form(self) -> "BatchCreate":
        if (self.tasks is None) == (self.template is None):
            raise ValueError("provide exactly one of `tasks` or `template`+`count`")
        if self.template is not None and not self.count:
            raise ValueError("`count` is required with `template`")
        if self.tasks is not None and not self.tasks:
            raise ValueError("`tasks` must not be empty")
        return self

    def expand(self) -> list[BatchItem]:
        if self.tasks is not None:
            return self.tasks
        base_seed = None
        if self.vary_seed:
            # Only types whose payload has a `seed` field can vary it; start from the given or default seed.
            from dtq.common.task_specs import TASK_TYPES

            spec = TASK_TYPES.get(self.template.type)
            field = spec.payload_model.model_fields.get("seed") if spec else None
            if field is not None:
                base_seed = int(self.template.payload.get("seed", field.default))
        items = []
        for i in range(self.count or 0):
            item = self.template.model_copy(deep=True)
            if base_seed is not None:
                item.payload = dict(item.payload, seed=base_seed + i)
            items.append(item)
        return items


class ScalingConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_workers: int | None = Field(None, ge=0, le=16)
    max_workers: int | None = Field(None, ge=1, le=16)
    manual_target: int | None = Field(None, ge=0, le=16)
    worker_capacity: int | None = Field(None, ge=1, le=8)
    scale_up_backlog_per_worker: float | None = Field(None, gt=0, le=1000)
    scale_up_utilization: float | None = Field(None, ge=0, le=1)
    scale_down_utilization: float | None = Field(None, ge=0, le=1)
    scale_down_backlog: int | None = Field(None, ge=0, le=100000)
    scale_up_sustain_seconds: int | None = Field(None, ge=0, le=600)
    scale_down_sustain_seconds: int | None = Field(None, ge=0, le=3600)
    cooldown_seconds: int | None = Field(None, ge=0, le=3600)
    interval_seconds: float | None = Field(None, ge=0.5, le=60)
    scale_step: int | None = Field(None, ge=1, le=4)
    graceful_timeout_seconds: int | None = Field(None, ge=1, le=600)


class ModeUpdate(BaseModel):
    mode: Literal["auto", "manual"]


class TargetUpdate(BaseModel):
    target: int | None = Field(None, ge=0, le=16)
    delta: int | None = Field(None, ge=-16, le=16)

    @model_validator(mode="after")
    def _one(self) -> "TargetUpdate":
        if (self.target is None) == (self.delta is None):
            raise ValueError("provide exactly one of `target` or `delta`")
        return self


class PauseRequest(BaseModel):
    seconds: float = Field(20.0, ge=1, le=300)


class BenchmarkRecord(BaseModel):
    experiment: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=200)
    trial: int = Field(1, ge=1, le=1000)
    started_at: str
    finished_at: str | None = None
    status: str = "completed"
    config: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    environment: dict[str, Any] = Field(default_factory=dict)
