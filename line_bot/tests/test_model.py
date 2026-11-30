from datetime import date, datetime, time

from shobodan_bot.model import (ExtractedEvent, Rsvp, merge_event, new_record, normalize_year,
                                render_description, render_rsvp_description, render_rsvp_title,
                                render_title)

TODAY = date(2026, 12, 10)


def ex(**kw) -> ExtractedEvent:
    base = dict(event_key=None, status="active", postponed_to=None, series=None, title=None,
                date=None, meeting_time=None, end=None, meeting_place=None, timeline=[],
                belongings=[], notes=[], rsvp=None, unknown_fields=[])
    base.update(kw)
    return ExtractedEvent(**base)


def dt(m, d):
    return datetime(2026, m, d, 9, 0)


def test_normalize_year_rolls_january_forward():
    assert normalize_year(date(2026, 1, 5), TODAY) == date(2027, 1, 5)
    assert normalize_year(date(2026, 11, 30), TODAY) == date(2026, 11, 30)


def test_merge_appends_belongings_and_dedupes_sources():
    rec = new_record(ex(title="秋季訓練", date=date(2026, 12, 6), belongings=["活動服"]), (dt(11, 20), "原文A"))
    rec, changes = merge_event(rec, ex(belongings=["活動服", "水筒"]), (dt(11, 22), "原文B"))
    assert rec.belongings == ["活動服", "水筒"]
    assert changes == ["持ち物に「水筒」を追加"]
    rec, changes = merge_event(rec, ex(), (dt(11, 23), "原文B"))
    assert [s for _, s in rec.sources] == ["原文A", "原文B"]
    assert changes == []


def test_merge_keeps_values_when_new_is_none():
    rec = new_record(ex(title="秋季訓練", date=date(2026, 12, 6), meeting_time=time(8, 30),
                        meeting_place="公民館"), (dt(11, 20), "A"))
    rec, _ = merge_event(rec, ex(meeting_place=None), (dt(11, 21), "B"))
    assert rec.meeting_place == "公民館" and rec.meeting_time == time(8, 30)
    assert rec.title == "秋季訓練"


def test_merge_reports_time_change():
    rec = new_record(ex(title="秋季訓練", date=date(2026, 12, 6), meeting_time=time(8, 30)), (dt(11, 20), "A"))
    rec, changes = merge_event(rec, ex(meeting_time=time(8, 0)), (dt(11, 21), "B"))
    assert changes == ["集合時刻を8:00に変更"]


def test_cancel_sets_title_prefix_and_clears_rsvp():
    rec = new_record(ex(title="秋季訓練", date=date(2026, 12, 6), rsvp=Rsvp(True, date(2026, 11, 25))),
                     (dt(11, 20), "A"))
    rec, changes = merge_event(rec, ex(status="cancelled"), (dt(11, 24), "中止です"))
    assert render_title(rec) == "【中止】秋季訓練"
    assert rec.rsvp is None and changes == ["中止"]


def test_postpone_with_date_moves_event():
    rec = new_record(ex(title="秋季訓練", date=date(2026, 11, 30)), (dt(11, 20), "A"))
    rec, changes = merge_event(rec, ex(status="postponed", postponed_to=date(2026, 12, 13)), (dt(11, 28), "延期"))
    assert rec.date == date(2026, 12, 13) and rec.status == "active"
    assert "11/30から延期" in render_description(rec, "○○分団")
    assert render_title(rec) == "秋季訓練"
    assert changes == ["12/13に延期"]


def test_postpone_without_date_marks_title():
    rec = new_record(ex(title="秋季訓練", date=date(2026, 11, 30)), (dt(11, 20), "A"))
    rec, _ = merge_event(rec, ex(status="postponed"), (dt(11, 28), "延期、日程未定"))
    assert render_title(rec) == "【延期・日程未定】秋季訓練"


def test_render_description_layout():
    rec = new_record(ex(title="秋季訓練", date=date(2026, 12, 6), meeting_time=time(8, 30),
                        meeting_place="○○公民館前",
                        timeline=[("08:30", "集合・点呼"), ("09:00", "放水訓練")],
                        belongings=["活動服", "ヘルメット"], notes=["雨天時は座学"],
                        rsvp=Rsvp(True, date(2026, 11, 25))), (dt(11, 20), "原文"))
    d = render_description(rec, "○○分団")
    assert d.splitlines()[0] == "🚒 秋季訓練"
    assert "集合: 8:30 ○○公民館前" in d
    assert "■ スケジュール\n08:30 集合・点呼\n09:00 放水訓練" in d
    assert "■ 持ち物\n活動服、ヘルメット" in d
    assert "■ その他\n雨天時は座学" in d
    assert "LINEグループ「○○分団」の投票で回答(11/25締切)" in d
    assert "—— 元の連絡 ——" in d
    assert d.rstrip().endswith("[11/20 受信] 原文")


def test_render_description_rsvp_unknown_deadline():
    rec = new_record(ex(title="X", date=date(2026, 12, 6), rsvp=Rsvp(True, None)), (dt(11, 20), "A"))
    assert "締切不明・要確認" in render_description(rec, "○○分団")


def test_rsvp_title_and_description_for_multiple_events():
    a = new_record(ex(title="訓練", date=date(2026, 12, 6)), (dt(11, 20), "A"))
    b = new_record(ex(title="機械点検", date=date(2026, 12, 14)), (dt(11, 20), "A"))
    assert render_rsvp_title([a], date(2026, 11, 25)) == "【要返信】訓練の参加可否(11/25締切)"
    assert render_rsvp_title([a, b], date(2026, 11, 25)) == "【要返信】訓練ほか1件の参加可否(11/25締切)"
    desc = render_rsvp_description([a, b], "○○分団")
    assert desc.splitlines()[0] == "回答方法: LINEグループ「○○分団」の投票で回答"
    assert "12/6 訓練" in desc and "12/14 機械点検" in desc


def test_new_record_without_title_uses_placeholder():
    rec = new_record(ex(date=date(2026, 12, 6)), (dt(11, 20), "A"))
    assert rec.title == "(無題)"


def test_status_none_keeps_postponed_marker():
    rec = new_record(ex(title="秋季訓練", date=date(2026, 11, 30), status="postponed"), (dt(11, 20), "A"))
    rec, _ = merge_event(rec, ex(status=None, belongings=["水筒"]), (dt(11, 22), "B"))
    assert render_title(rec) == "【延期・日程未定】秋季訓練"


def test_status_none_keeps_cancelled():
    rec = new_record(ex(title="秋季訓練", date=date(2026, 12, 6), status="cancelled"), (dt(11, 20), "A"))
    rec, _ = merge_event(rec, ex(status=None, notes=["連絡"]), (dt(11, 22), "B"))
    assert render_title(rec) == "【中止】秋季訓練"


def test_postponed_gets_new_date_without_status():
    rec = new_record(ex(title="秋季訓練", date=date(2026, 11, 30)), (dt(11, 20), "A"))
    rec, _ = merge_event(rec, ex(status="postponed"), (dt(11, 22), "延期"))
    rec, changes = merge_event(rec, ex(status=None, date=date(2026, 12, 20)), (dt(11, 25), "12/20に決定"))
    assert rec.status == "active" and rec.date == date(2026, 12, 20) and rec.moved_from == date(2026, 11, 30)
    assert render_title(rec) == "秋季訓練"


def test_new_record_with_status_none_is_active():
    rec = new_record(ex(title="X", date=date(2026, 12, 6), status=None), (dt(11, 20), "A"))
    assert rec.status == "active"
