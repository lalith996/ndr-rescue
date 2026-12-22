from datetime import datetime

import pytest

from app.agent.slots import IST

# A Tuesday, 11:00 in India. The window is Tue 22 to Fri 25 Dec.
TUESDAY = datetime(2026, 12, 22, 11, 0, tzinfo=IST)


@pytest.fixture
def clock():
    return lambda: TUESDAY
