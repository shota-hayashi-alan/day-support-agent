import json
from datetime import date, datetime, time
from types import SimpleNamespace

from conftest import make_record
from shobodan_bot.extract import SCHEMA, build_prompt, extract, parse_output


class FakeAnthropic:
    def __init__(self, output=None, stop_reason="end_turn"):
        self.output, self.stop_reason, self.last_kwargs = output, stop_reason, None
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.last_kwargs = kwargs
        content = [] if self.output is None else [SimpleNamespace(type="text", text=json.dumps(self.output))]
        return SimpleNamespace(content=content, stop_reason=self.stop_reason)


def test_parse_output_multi_events():
    got = parse_output({"is_shobodan_notice": True, "events": [
        {"event_key": None, "status": "active", "title": "年末夜警(1/2日目)", "date": "2026-12-29",
         "meeting_time": "19:00", "belongings": ["懐中電灯"], "rsvp": {"required": True, "deadline": "2026-12-20"}},
        {"event_key": "abc", "status": "cancelled", "title": "訓練", "date": "2026-12-06"}]})
    assert got.is_notice and len(got.events) == 2
    assert got.events[0].meeting_time == time(19, 0) and got.events[0].rsvp.deadline == date(2026, 12, 20)
    assert got.events[1].event_key == "abc" and got.events[1].status == "cancelled"


def test_parse_output_bad_values_become_unknown():
    got = parse_output({"is_shobodan_notice": True,
                        "events": [{"title": "X", "date": "12月頃", "meeting_time": "朝", "status": "???"}]})
    e = got.events[0]
    assert e.date is None and e.meeting_time is None and e.status is None
    assert {"date", "meeting_time"} <= set(e.unknown_fields)


def test_parse_output_timeline_pairs():
    got = parse_output({"is_shobodan_notice": True, "events": [
        {"title": "X", "timeline": [{"time": "09:00", "what": "放水訓練"}]}]})
    assert got.events[0].timeline == [("09:00", "放水訓練")]


def test_build_prompt_contains_today_existing_and_texts():
    rec = make_record(id="r1", title="秋季訓練", date=date(2026, 12, 6))
    p = build_prompt([(datetime(2026, 11, 30, 9, 0), "持ち物追加: 水筒")], date(2026, 11, 30), [rec])
    assert "2026-11-30(月)" in p and "r1" in p and "秋季訓練" in p and "持ち物追加: 水筒" in p


def test_extract_uses_json_schema_output_and_fallbacks():
    client = FakeAnthropic(output={"is_shobodan_notice": False, "events": []})
    got = extract(client, "claude-opus-5-5", [(datetime(2026, 11, 30, 9), "こんにちは")], date(2026, 11, 30), [])
    assert got.is_notice is False
    kw = client.last_kwargs
    assert kw["output_config"]["format"] == {"type": "json_schema", "schema": SCHEMA}
    assert kw["fallbacks"] == "default" and "tool_choice" not in kw


def test_extract_refusal_is_not_notice():
    client = FakeAnthropic(output=None, stop_reason="refusal")
    got = extract(client, "m", [(datetime(2026, 11, 30, 9), "x")], date(2026, 11, 30), [])
    assert got.is_notice is False and got.events == []


def test_parse_output_status_null_means_not_mentioned():
    got = parse_output({"is_shobodan_notice": True, "events": [{"event_key": "r1", "status": None}]})
    assert got.events[0].status is None


def test_schema_status_is_nullable():
    status = SCHEMA["properties"]["events"]["items"]["properties"]["status"]
    assert {"type": "null"} in status["anyOf"]
    assert {"type": "string", "enum": ["active", "cancelled", "postponed"]} in status["anyOf"]


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def test_schema_enums_match_their_declared_type():
    # 構造化出力のルール: enum の値はすべて、その場所で宣言した type に合っていなければならない
    py = {"string": str, "null": type(None), "boolean": bool, "integer": int, "number": (int, float)}
    for node in _walk(SCHEMA):
        if "enum" in node:
            types = node["type"] if isinstance(node["type"], list) else [node["type"]]
            assert len(types) == 1, node
            assert all(isinstance(v, py[types[0]]) for v in node["enum"]), node


def test_build_client_has_bounded_timeout():
    from shobodan_bot.extract import build_client
    c = build_client("k")
    assert c.timeout == 90 and c.max_retries == 1


def test_extract_haiku_sends_no_server_side_fallback():
    client = FakeAnthropic(output={"is_shobodan_notice": False, "events": []})
    extract(client, "claude-haiku-5-5", [(datetime(2026, 11, 30, 9), "x")], date(2026, 11, 30), [])
    assert "fallbacks" not in client.last_kwargs and "betas" not in client.last_kwargs
    assert client.last_kwargs["model"] == "claude-haiku-5-5"


def test_default_model_is_haiku():
    from shobodan_bot.config import DEFAULT_MODEL
    assert DEFAULT_MODEL == "claude-haiku-5-5"
