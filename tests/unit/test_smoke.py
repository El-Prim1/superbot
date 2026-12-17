from config.settings import BOT_TOKEN, PORT, SCHEDULER_TIMEZONE


def test_settings_defaults():
    assert SCHEDULER_TIMEZONE == "UTC"
    assert PORT == 8080
