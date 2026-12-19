import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyst.data import DataStore  # noqa: E402


@pytest.fixture()
def store() -> DataStore:
    s = DataStore()
    s.load_demo()
    return s
