from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

from . import owners

# `input-limits-v1`: worker names and capability names are plain ASCII, so a name can't
# hide a newline, a NUL, a right-to-left override or HTML in logs, reports or pages.
WORKER_ID_PATTERN = r"^[A-Za-z0-9._:-]{3,80}$"
# Owner labels (`owner-name-v1`): the person or group who runs a rig.
OWNER_PATTERN = r"^[A-Za-z0-9._-]{1,64}$"
Capability = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9:._-]{0,63}$")]
MAX_CAPABILITIES = 16
# Same bound as app/input_limits.MAX_TIMESTAMP (2^53): any real date fits, SQLite can store it.
MAX_TIMESTAMP = 2 ** 53

# `plain-fields-v1` (code audit, hundred-and-fifty-fifth pass, 0.5.262): every request body
# is read field for field as written. Before, Pydantic's defaults ignored a key it didn't
# know (so `"target_wroker"` turned an aimed hidden test into one any rig could take, and
# `"blend_chek"` skipped the blend check, both with 200) and turned other spellings into
# the type it wanted (`"10"`, `"1_0"`, `10.0` and `true` became numbers, `"yes"`, `"on"`
# and `1` became true). Now an unknown key and a value of the wrong JSON type are 422.
PLAIN_FIELDS_RULE = "plain-fields-v1"


class PlainBody(BaseModel):
    """Base of every request body: no unknown keys, no value turned into another type."""
    model_config = ConfigDict(extra="forbid", strict=True)


class WorkerRegistration(PlainBody):
    worker_id: str = Field(pattern=WORKER_ID_PATTERN)
    capabilities: list[Capability] = Field(default_factory=lambda: ["demo:sha256"],
                                           max_length=MAX_CAPABILITIES)
    # One-time code from the operator. Needed for a new worker; an existing worker
    # updates its capabilities by sending its key instead.
    enrollment_code: str | None = Field(default=None, min_length=16, max_length=200)


class EnrollmentCreate(PlainBody):
    """Operator-only. `owner` names the person or group who runs the rig. Workers with the
    same owner never audit or break ties on each other's results."""
    owner: str = Field(pattern=OWNER_PATTERN)
    ttl_seconds: int = Field(default=86400, ge=60, le=7 * 86400)
    # `practice-guard-v2`: must say `true` on a practice ledger (a rehearsal's test rigs)
    # and is refused on a real one, like `workers enroll --practice`. Only JSON true/false.
    practice: StrictBool = False


class PauseRequest(PlainBody):
    """Operator-only emergency pause (`pause-v1`, app/incident.py). The reason is kept in
    the audit trail and shown to the operator; it is never public or logged."""
    reason: str = Field(min_length=1, max_length=200)


# Longest payload a job may have, as sent and (`payload-form-v1`) once written in the
# standard form the coordinator signs.
MAX_PAYLOAD_CHARS = 4096


class JobCreate(PlainBody):
    task_type: str = Field(default="demo:sha256", pattern="^(demo:sha256|llm:generate)$")
    # `payload-form-v1`: for llm:generate the coordinator rewrites this into one standard
    # form before signing it (see tasks.PAYLOAD_FORM_RULE); the reply has the signed form.
    payload: str = Field(min_length=1, max_length=MAX_PAYLOAD_CHARS)
    # Leave out to get the default: 1, or the task type's number when POINTS_TABLE is set
    # (app/points.py). With a table, any other number is refused.
    reward_points: int | None = Field(default=None, ge=0, le=1000)
    ttl_seconds: int = Field(default=300, ge=10, le=3600)


class ChallengeCreate(JobCreate):
    """A hidden known-answer job. `expected_result` is stored but never sent to workers.

    By default any worker may take it (first-come). To aim it (threat model #1 and #8),
    set at most one of:
      target_worker  only this worker can take it, until the job's own deadline
      target_owner   a random active rig of this owner label (`owner-aim-v1`); any of
                     their other eligible rigs may take it in its place, so none of their
                     cards sees itself passed over (a named aim can't be shared)
      target_tier    a random active worker in this trust tier (`audit-tier-v1`:
                     new, suspect or established), worked out when it is handed out
    Workers can't tell an aimed test from normal work either.

    `ttl_seconds` (`test-window-v1`): leave it out and the coordinator copies the deadline
    window of a random recent normal job of the same type, so the deadline can't give the
    test away. A number you send is used as is (operator health warns when no recent
    normal job of that type has it).

    `blend_check` (`blend-check-v1`): true runs operator health's three "stands out"
    checks (settings, number ranges, question length) on this test *before* queuing it;
    if any fires, nothing is queued and the answer is `409` naming what stands out (names
    only). `challenge_pool issue` sends it by default. Off by default here so older scripts
    keep working.

    `answer_model_sha256` (`answer-model-v1`): the sha256 of the model file the expected
    answer was made with. When given, a test whose file isn't the one pinned now is refused
    (`409`, nothing queued), and so is a hash for a task that runs no model (`422`).
    `challenge_pool issue` always sends it for model tasks. Optional so older scripts keep
    working; the reply's `answer_model.checked` says whether it was checked."""
    ttl_seconds: int | None = Field(default=None, ge=10, le=3600)  # type: ignore[assignment]
    blend_check: bool = False
    answer_model_sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")
    expected_result: str = Field(min_length=1, max_length=8192)
    target_worker: str | None = Field(default=None, pattern=WORKER_ID_PATTERN)
    target_tier: Literal["new", "suspect", "established"] | None = None
    # Same shape as an enrollment's owner label; saved in lower case like the label.
    target_owner: str | None = Field(default=None, pattern=OWNER_PATTERN)

    @model_validator(mode="after")
    def _one_target(self) -> "ChallengeCreate":
        aims = [a for a in (self.target_worker, self.target_tier, self.target_owner)
                if a is not None]
        if len(aims) > 1:
            raise ValueError("set at most one of target_worker, target_owner, target_tier")
        return self

    def target(self) -> str | None:
        if self.target_worker is not None:
            return f"worker:{self.target_worker}"
        if self.target_owner is not None:
            return f"owner:{owners.canonical(self.target_owner)}"
        if self.target_tier is not None:
            return f"tier:{self.target_tier}"
        return None


class JobEnvelope(BaseModel):
    job_id: str
    task_type: str
    payload: str
    payload_hash: str
    reward_points: int
    expires_at: int
    # Versioned manifest (see app/schemas.py). Both are covered by the signature.
    schema_version: str
    model_sha256: str | None = None
    signature: str


class ResultSubmission(PlainBody):
    # Optional: the worker is identified by its key. If sent, it must match the key.
    worker_id: str | None = Field(default=None, min_length=3, max_length=80)
    result: str = Field(min_length=1, max_length=8192)
    result_hash: str = Field(pattern="^[0-9a-f]{64}$")
    started_at: int = Field(ge=0, le=MAX_TIMESTAMP)
    completed_at: int = Field(ge=0, le=MAX_TIMESTAMP)
    # Versioned receipt (see app/schemas.py). Optional here so an outdated worker gets a
    # clear "unsupported receipt_version" message instead of a bare validation error.
    receipt_version: str | None = Field(default=None, max_length=32)
    job_schema_version: str | None = Field(default=None, max_length=32)
    payload_hash: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    model_sha256: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
