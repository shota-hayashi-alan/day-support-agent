import json
from pathlib import Path

import pytest

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def load():
    return lambda name: json.loads((FIX / name).read_text(encoding="utf-8"))
