"""Bulgarian time for commands run by hand on the server (client data, 03.12.2026)."""


def test_a_command_without_tz_uses_bulgarian_time_and_an_explicit_tz_wins():
    """The server clock is UTC. The services get TZ=Europe/Sofia from systemd, but `python -m docautomate.<command>`
    run by hand did not, so the history lines it wrote were two hours early. Importing the package now sets
    Bulgarian time when TZ is unset; a TZ that is set is left alone; Windows (no tzset) keeps its own settings."""
    import docautomate
    calls = []
    env = {}
    assert docautomate.use_bulgarian_time(env, lambda: calls.append("tzset")) is True
    assert env == {"TZ": "Europe/Sofia"} and calls == ["tzset"], "unset: Bulgarian time, applied at once"
    env = {"TZ": "UTC"}
    assert docautomate.use_bulgarian_time(env, lambda: calls.append("again")) is False
    assert env == {"TZ": "UTC"} and calls == ["tzset"], "an explicit TZ wins"
    env = {}
    assert docautomate.use_bulgarian_time(env, None) is False and env == {}, "no tzset (Windows): untouched"
