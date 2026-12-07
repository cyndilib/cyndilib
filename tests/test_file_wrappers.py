import pytest
from _test_file_wrappers import event_array_sizes_match, timecode_from_hms


@pytest.mark.parametrize(
    ('hours', 'minutes', 'seconds', 'expected'),
    [
        (10, 0, 0, 360_000_000_000),
        (1, 2, 3, 37_230_000_000),
        (-1, 2, 3, -34_770_000_000),
        (0, 0, 922_337_203_685, 9_223_372_036_850_000_000),
    ],
)
def test_timecode_from_hms(hours, minutes, seconds, expected):
    assert timecode_from_hms(hours, minutes, seconds) == expected


def test_event_array_sizes():
    assert event_array_sizes_match()
