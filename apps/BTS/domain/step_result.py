# ./domain/step_result.py

from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any
from datetime import datetime

@dataclass
class StepResult:
    """Result of a single executed test step."""
    step_number: int
    device: str
    action: str
    command: str
    timestamp: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    
    response: Optional[str] = None            # Raw response payload.
    result: str = "N/A"                       # PASS / FAIL / SKIP / N/A
    info: str = ""                            # Detailed explanation or error message.

    # Numeric measurement results when applicable.
    measurement_items: List[str] = field(default_factory=list)
    measurement_values: List[float] = field(default_factory=list)
    measurement_units: List[str] = field(default_factory=list)
    lower_limits: List[float] = field(default_factory=list)
    upper_limits: List[float] = field(default_factory=list)
    
    test_item: str = ""
    test_description: str = ""

    # Extensible metadata for advanced reporting.
    metadata: Dict[str, Any] = field(default_factory=dict)