"""Strategic planner orchestration: update gate, bounded correction, validation, memory.

Synchronous and single-caller: do not share one ``StrategicPlanner`` between
threads. The injected ``TextModel`` owns timeouts and cancellation. There is
at most one corrective retry for invalid output. Provider errors are not retried;
all attempts use the same model budget. No heuristic fallback exists.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Protocol

from ..llm.progress import ModelProgress
from .models import (
    FAILED, INVALID_INPUT, UNCHANGED, UPDATED, InputError, OutputError,
    PlannerResult, StrategicAssessment, StrategicSnapshot, parse_assessment, parse_plan_update,
)
from ..game import modes
from .prompts import build_user_message, plan_engine, prompt_version_for, system_instruction


class TextModel(Protocol):
    def complete(self, *, system: str, user: str) -> str: ...


class StrategicPlanner:
    def __init__(self, model: TextModel, *, transcript_path: str | Path | None = None,
                 progress: ModelProgress | None = None, combat_delegated: bool = False,
                 reasoning_effort: str | None = None):
        """``transcript_path``: optional local JSONL log of model calls. Keep it
        under the Git-ignored ``traces/`` directory. ``reasoning_effort`` replaces the
        model's configured effort for planner calls when the model takes one per call."""
        self._model = model
        self._options = ({"reasoning_effort": reasoning_effort}
                         if reasoning_effort is not None and getattr(model, "accepts_reasoning_effort", False)
                         else {})
        self._transcript = Path(transcript_path) if transcript_path else None
        self.progress = progress or ModelProgress()
        self._combat_delegated = combat_delegated
        self.reset()

    # -- state -----------------------------------------------------------------
    def reset(self) -> None:
        self._run_id: str | None = None
        self._assessment: StrategicAssessment | None = None   # last accepted
        self._assessed: StrategicSnapshot | None = None       # snapshot it was built from
        self._latest_checked: StrategicSnapshot | None = None
        self._revisions: dict[int, str] = {}                  # revision -> snapshot_id (this run)
        self.last_attempts: list[dict] = []

    @property
    def assessment(self) -> StrategicAssessment | None:
        """Last accepted assessment (may not match the latest facts)."""
        return self._assessment

    @property
    def latest_checked(self) -> StrategicSnapshot | None:
        return self._latest_checked

    # -- main entry --------------------------------------------------------------
    def update(self, snapshot: StrategicSnapshot | Mapping[str, Any], *, force: bool = False) -> PlannerResult:
        if not isinstance(snapshot, StrategicSnapshot):
            try:
                snapshot = StrategicSnapshot(**dict(snapshot))
            except (InputError, TypeError) as e:
                return self._invalid(f"invalid snapshot: {e}")
        admitted = self._admit(snapshot)
        if isinstance(admitted, PlannerResult):
            return admitted
        character, version = admitted

        reason = self._refresh_reason(snapshot, force)
        if reason is None:
            return self._result(UNCHANGED, snapshot, model_called=False,
                                diagnostic=None if self._assessed.snapshot_id == snapshot.snapshot_id else
                                f"facts unchanged; reusing assessment of revision {self._assessment.input_revision}")
        return self._call_model(snapshot, reason, character, version)

    def adopt(self, snapshot: StrategicSnapshot, plan_update: Any) -> PlannerResult:
        """Take the plan a decision reply carried next to its choice, as the assessment of ``snapshot``.

        No model is called here: the map decision already wrote the plan in the call that chose the room.
        The stored assessment then holds the summary, the standing plan and the change note. A missing or
        invalid plan fails like a rejected planner reply and leaves the previous assessment in place."""
        admitted = self._admit(snapshot)
        if isinstance(admitted, PlannerResult):
            return admitted
        _, version = admitted
        self.last_attempts = []
        try:
            content = parse_plan_update(plan_update, snapshot.facts, engine=plan_engine())
        except OutputError as e:
            diag = f"plan update from the map decision rejected: {e}"
            self._log(snapshot, version, None, None, FAILED, diag)
            return self._result(FAILED, snapshot, model_called=False, diagnostic=diag)
        self._assessment = StrategicAssessment(
            run_id=snapshot.run_id, input_revision=snapshot.revision, snapshot_id=snapshot.snapshot_id,
            facts_hash=snapshot.facts_hash, data_source=snapshot.data_source, live_validated=snapshot.live_validated,
            prompt_version=version, content=content)
        self._assessed = snapshot
        self._log(snapshot, version, None, json.dumps(content, ensure_ascii=False), UPDATED, "written by the map decision")
        return self._result(UPDATED, snapshot, model_called=False, diagnostic="written by the map decision")

    def _admit(self, snapshot: StrategicSnapshot) -> PlannerResult | tuple:
        """Bind a snapshot to this run's sequence: (character, prompt version), or the result that refuses it."""
        if snapshot.run_id != self._run_id:
            # New run: forget everything first, so a failed first call cannot
            # leave the previous run's strategy around.
            self.reset()
            self._run_id = snapshot.run_id

        known = self._revisions.get(snapshot.revision)
        if known is not None and known != snapshot.snapshot_id:
            return self._invalid(f"revision {snapshot.revision} was already supplied with different content")
        latest = self._latest_checked.revision if self._latest_checked else None
        if latest is not None and snapshot.revision < latest:
            return self._invalid(f"revision {snapshot.revision} is older than the latest checked revision {latest}")

        character = (snapshot.facts.get("run") or {}).get("character")
        # A Dread run reads the Dread set of strategies, whose versions differ, so a plan is never carried
        # from one mode into the other.
        version = prompt_version_for(character, modes.of_run(snapshot.facts.get("run")))
        if self._assessment is not None and self._assessment.prompt_version != version:
            self._assessment = self._assessed = None
        self._revisions[snapshot.revision] = snapshot.snapshot_id
        self._latest_checked = snapshot
        return character, version

    def _refresh_reason(self, snap: StrategicSnapshot, force: bool) -> str | None:
        if self._assessment is None:
            return "no assessment yet"
        if force:
            return "forced"
        if snap.snapshot_id == self._assessed.snapshot_id:
            return None
        if snap.facts_hash != self._assessment.facts_hash:
            return "strategic facts changed"
        if "combat_finished" in snap.change_reasons and snap.revision > self._assessed.revision:
            return "new combat_finished revision"
        return None

    def _call_model(self, snap: StrategicSnapshot, reason: str, character: str | None, version: str) -> PlannerResult:
        system = system_instruction(character=character, combat_delegated=self._combat_delegated,
                                    mode=modes.of_run(snap.facts.get("run")))
        self.last_attempts = []
        correction = None
        for attempt in (1, 2):
            user = build_user_message(snap, self._assessment, correction=correction)
            retry_kind = "corrective" if correction is not None else None
            record = {"attempt": attempt, "response_text": None, "error": None, "call": None,
                      "retry_kind": retry_kind}
            self.last_attempts.append(record)
            try:
                with self.progress.call("strategy", attempt, revision=snap.revision, retry_kind=retry_kind):
                    text = self._model.complete(system=system, user=user, **self._options)
            except Exception as e:  # provider failures are never retried
                diag = f"model call failed ({reason}): {type(e).__name__}: {e}"
                record["error"] = diag
                call = getattr(self._model, "last_call", None)
                record["call"] = call.to_dict() if hasattr(call, "to_dict") else None
                self._log(snap, version, user, None, FAILED, diag)
                return self._result(FAILED, snap, model_called=True, diagnostic=diag)
            call = getattr(self._model, "last_call", None)
            record["call"] = call.to_dict() if hasattr(call, "to_dict") else None
            if isinstance(text, str):
                record["response_text"] = text
            try:
                content = parse_assessment(text, snap.facts, engine=plan_engine())
                self.progress.emit("reply_accepted", "strategy", attempt, revision=snap.revision)
                break
            except OutputError as e:
                self.progress.emit("reply_rejected", "strategy", attempt, error=str(e), revision=snap.revision)
                record["error"] = str(e)
                diag = f"model output rejected ({reason}): {e}"
                self._log(snap, version, user, text, FAILED, diag)
                if attempt == 2:
                    return self._result(FAILED, snap, model_called=True,
                                        diagnostic=f"invalid after one corrective retry: {diag}")
                correction = {"validation_error": str(e), "rejected_output": record["response_text"]}
                self.progress.emit("retry_scheduled", "strategy", attempt, delay_s=0,
                                   error="invalid assessment", revision=snap.revision)

        self._assessment = StrategicAssessment(
            run_id=snap.run_id, input_revision=snap.revision, snapshot_id=snap.snapshot_id,
            facts_hash=snap.facts_hash, data_source=snap.data_source, live_validated=snap.live_validated,
            prompt_version=version, content=content)
        self._assessed = snap
        self._log(snap, version, user, text, UPDATED, reason)
        return self._result(UPDATED, snap, model_called=True, diagnostic=reason)

    # -- results -----------------------------------------------------------------
    def _result(self, status, snap, *, model_called, diagnostic) -> PlannerResult:
        a = self._assessment
        applies = a is not None and a.run_id == snap.run_id and a.facts_hash == snap.facts_hash
        if status == FAILED and a is None:
            diagnostic = f"{diagnostic}; no assessment available"
        elif status == FAILED:
            diagnostic = (f"{diagnostic}; previous assessment (revision {a.input_revision}) is historical"
                          f"{' and still matches current facts' if applies else ' and does NOT match current facts'}")
        return PlannerResult(status=status, assessment=a, applies_to_current_facts=applies,
                             snapshot_id=snap.snapshot_id, latest_checked_revision=snap.revision,
                             model_called=model_called, diagnostic=diagnostic)

    def _invalid(self, diagnostic: str) -> PlannerResult:
        latest = self._latest_checked
        a = self._assessment
        applies = bool(a and latest and a.facts_hash == latest.facts_hash)
        return PlannerResult(status=INVALID_INPUT, assessment=a, applies_to_current_facts=applies,
                             snapshot_id=None, latest_checked_revision=latest.revision if latest else None,
                             model_called=False, diagnostic=diagnostic)

    # -- local transcript ----------------------------------------------------------
    def _log(self, snap, version, user, text, status, diagnostic) -> None:
        if self._transcript is None:
            return
        rec = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "note": "Recorded model call. Model outputs are not reproducible by resampling.",
            "prompt_version": version, "run_id": snap.run_id, "revision": snap.revision,
            "snapshot_id": snap.snapshot_id, "data_source": snap.data_source,
            "live_validated": snap.live_validated, "status": status, "diagnostic": diagnostic,
            "user_message": user,
            "model_text": text if isinstance(text, str) else None,
        }
        self._transcript.parent.mkdir(parents=True, exist_ok=True)
        with open(self._transcript, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
