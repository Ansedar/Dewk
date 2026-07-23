"""Filter-profile persistence and validation tests.

Run directly:   python tests/test_filters.py
Or with pytest: pytest tests/test_filters.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dewkFilters import FilterProfile, load_profiles, save_profiles


def test_round_trip():
    profiles = [
        FilterProfile(name="Cleanroom", temp_enabled=True, temp_min=68, temp_max=72,
                      hum_enabled=True, hum_min=30, hum_max=50, unit="F"),
        FilterProfile(name="Storage", hum_enabled=True, hum_min=20, hum_max=60, unit="C"),
    ]
    path = tempfile.mktemp(suffix=".json")
    try:
        save_profiles(profiles, path)
        loaded = load_profiles(path)
        assert len(loaded) == 2
        assert loaded[0].name == "Cleanroom"
        assert loaded[0].temp_limits() == (68, 72)
        assert loaded[0].hum_limits() == (30, 50)
        # Storage profile has no temperature band enabled.
        assert loaded[1].temp_limits() is None
        assert loaded[1].hum_limits() == (20, 60)
        assert loaded[1].unit == "C"
    finally:
        if os.path.exists(path):
            os.remove(path)


def test_missing_file_is_empty():
    assert load_profiles(tempfile.mktemp(suffix=".json")) == []


def test_validate_rejects_bad_profiles():
    for bad in (
        FilterProfile(name=""),                                   # no name
        FilterProfile(name="x"),                                  # no band enabled
        FilterProfile(name="x", temp_enabled=True),               # band missing limits
        FilterProfile(name="x", temp_enabled=True, temp_min=9, temp_max=1),  # min>max
    ):
        try:
            bad.validate()
        except ValueError:
            continue
        raise AssertionError(f"expected ValueError for {bad}")

    # A well-formed profile validates without raising.
    FilterProfile(name="ok", temp_enabled=True, temp_min=1, temp_max=2).validate()


if __name__ == "__main__":
    test_round_trip()
    test_missing_file_is_empty()
    test_validate_rejects_bad_profiles()
    print("filter profiles: OK")
