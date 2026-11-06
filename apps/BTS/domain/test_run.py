# ./domain/test_run.py
'''Aggregate a full test run, which consists of multiple test steps and their results.'''

from dataclasses import dataclass, field
from typing import List
from datetime import datetime

# Impoer modules
from domain.step_result import StepResult
from domain.test_step import TestStep

@dataclass
class TestRun:
    run_id: str
    metadata: dict       # ProductID, WorkOrder, ...
    start_time: datetime
    steps: List[TestStep]
    results: List[StepResult] = field(default_factory=list)
    overall_result: bool = True

    @staticmethod
    def generate_run_id(now: datetime | None = None) -> str:
        timestamp = now or datetime.now()
        return f"Test-{timestamp.strftime('%Y%m%d-%H%M%S-%f')}"