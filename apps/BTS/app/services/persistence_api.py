"""Persistence API contract for future database backends (for example PostgreSQL)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from domain.test_run import TestRun


@dataclass(frozen=True)
class TestRunSummaryPayload:
    """Canonical run-level payload for external persistence."""

    run_id: str
    product_id: str
    product_serial: str
    work_order: str
    employee_id: str
    starting_timestamp: str
    run_status: str
    start_time: str
    total_steps: int
    details_file: str = ""


@dataclass(frozen=True)
class TestRunStepPayload:
    """Canonical step-level payload for external persistence."""

    run_id: str
    step_number: int
    timestamp: str
    device: str
    action: str
    command: str
    result: str
    response: str
    info: str
    test_item: str
    test_description: str
    measurement_items: list[str] = field(default_factory=list)
    measurement_values: list[Any] = field(default_factory=list)
    measurement_units: list[str] = field(default_factory=list)
    lower_limits: list[Any] = field(default_factory=list)
    upper_limits: list[Any] = field(default_factory=list)


class TestResultPersistenceApi(ABC):
    """Interface to persist test-run data into external systems."""

    @abstractmethod
    def save_test_run_summary(self, payload: TestRunSummaryPayload) -> Optional[str]:
        """Persist one run summary and optionally return a backend record identifier."""

    @abstractmethod
    def save_test_run_steps(self, payloads: Sequence[TestRunStepPayload]) -> None:
        """Persist all step-level records for a run."""


class TestResultPayloadMapper:
    """Build persistence payloads from in-memory domain objects."""

    @staticmethod
    def build_summary_payload(test_run: TestRun, details_file: str = "") -> TestRunSummaryPayload:
        """Map a TestRun into the run-level persistence payload."""
        run_status = test_run.metadata.get("RunStatus", "PASS" if test_run.overall_result else "FAIL")
        return TestRunSummaryPayload(
            run_id=test_run.run_id,
            product_id=test_run.metadata.get("ProductID", ""),
            product_serial=test_run.metadata.get("ProductSerial", ""),
            work_order=test_run.metadata.get("WorkOrder", ""),
            employee_id=test_run.metadata.get("EmployeeID", ""),
            starting_timestamp=test_run.metadata.get("StartingTimestamp", ""),
            run_status=run_status,
            start_time=test_run.start_time.strftime("%Y-%m-%d %H:%M:%S"),
            total_steps=len(test_run.results),
            details_file=details_file,
        )

    @staticmethod
    def build_step_payloads(test_run: TestRun) -> list[TestRunStepPayload]:
        """Map every StepResult of a run into a step-level persistence payload."""
        payloads: list[TestRunStepPayload] = []
        for step_result in test_run.results:
            payloads.append(
                TestRunStepPayload(
                    run_id=test_run.run_id,
                    step_number=step_result.step_number,
                    timestamp=step_result.timestamp,
                    device=step_result.device,
                    action=step_result.action,
                    command=step_result.command,
                    result=step_result.result,
                    response=step_result.response or "",
                    info=step_result.info,
                    test_item=step_result.test_item,
                    test_description=step_result.test_description,
                    measurement_items=list(step_result.measurement_items),
                    measurement_values=list(step_result.measurement_values),
                    measurement_units=list(step_result.measurement_units),
                    lower_limits=list(step_result.lower_limits),
                    upper_limits=list(step_result.upper_limits),
                )
            )
        return payloads
