from shobodan_bot import config


class FakeSSM:
    def __init__(self):
        self.calls = []

    def get_parameters(self, Names, WithDecryption):
        assert WithDecryption is True
        self.calls.append(Names)
        return {"Parameters": [{"Name": n, "Value": "v:" + n} for n in Names], "InvalidParameters": []}


def test_load_settings_reads_all_secrets_in_one_call(monkeypatch):
    monkeypatch.setattr(config, "_cache", None)
    monkeypatch.setenv("OWNER_LINE_USER_ID", "U1")
    monkeypatch.setenv("TABLE_NAME", "t")
    monkeypatch.setenv("CALENDAR_ID", "me@gmail.com")
    ssm = FakeSSM()
    s = config.load_settings(ssm)
    assert len(ssm.calls) == 1
    assert s.google_service_account_json == "v:/shobodan-bot/google/service_account_json"
    assert s.line_channel_secret == "v:/shobodan-bot/line/channel_secret"
    assert s.calendar_id == "me@gmail.com"


def test_load_settings_reports_missing_parameter(monkeypatch):
    import pytest
    monkeypatch.setattr(config, "_cache", None)

    class Missing(FakeSSM):
        def get_parameters(self, Names, WithDecryption):
            return {"Parameters": [], "InvalidParameters": Names}
    with pytest.raises(RuntimeError, match="line/channel_secret"):
        config.load_settings(Missing())
