from shobodan_bot import config


class FakeSSM:
    def __init__(self):
        self.names = []

    def get_parameter(self, Name, WithDecryption):
        assert WithDecryption is True
        self.names.append(Name)
        return {"Parameter": {"Value": "v:" + Name}}


def test_load_settings_reads_service_account_json(monkeypatch):
    monkeypatch.setattr(config, "_cache", None)
    monkeypatch.setenv("OWNER_LINE_USER_ID", "U1")
    monkeypatch.setenv("TABLE_NAME", "t")
    monkeypatch.setenv("CALENDAR_ID", "me@gmail.com")
    ssm = FakeSSM()
    s = config.load_settings(ssm)
    assert s.google_service_account_json == "v:/shobodan-bot/google/service_account_json"
    assert s.calendar_id == "me@gmail.com"
    assert not any("refresh_token" in n for n in ssm.names)
