from stallarr.models import TrackerEntry


def test_malformed_tracker_url_has_empty_host():
    """E-29: urlparse raises ValueError on 'http://[bad'; it must not abort a scan."""
    assert TrackerEntry(url="http://[bad").host == ""
    assert TrackerEntry(url="https://Tracker.Example/announce").host == "tracker.example"
