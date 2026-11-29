from jma_bosai_mcp.warnings import Warning, active_for, format_warnings, office_of


def test_office_of_toki(load):
    assert office_of("2121200", load("area_gifu_toki.json")) == ("210000", "土岐市")


def test_real_data_toki_has_none(load):
    # 2026-11-29 10:15 の実データ: 土岐市は雷注意報が「解除」→ 発表中なし
    ws, latest = active_for(load("warning_r8_210000.json"), "2121200")
    assert ws == []
    assert latest == "2026-11-29T10:15:00+09:00"
    assert "発表中の警報・注意報はありません" in format_warnings("土岐市", ws, latest)


def _report(dt, kinds, area="2121200"):
    return {"reportDatetime": dt, "warning": {"class20Items": [{"areaCode": area, "kinds": kinds}]}}


def test_merges_reports_and_sorts_by_level():
    reports = [
        _report("2026-07-01T10:00:00+09:00", [{"code": "14", "status": "継続"}]),
        _report("2026-07-01T11:00:00+09:00", [{"code": "43", "status": "発表"}, {"code": "29", "status": "解除"}]),
        _report("2026-07-01T11:00:00+09:00", [{"code": "03", "status": "発表"}], area="2120400"),  # 他の市
    ]
    ws, latest = active_for(reports, "2121200")
    assert [w.label for w in ws] == ["大雨危険警報（警戒レベル4相当）", "雷注意報"]
    assert latest == "2026-07-01T11:00:00+09:00"


def test_names_change_by_level():
    assert Warning("15", "強風", 20, "発表").label == "強風注意報"
    assert Warning("05", "暴風", 30, "発表").label == "暴風警報"
    assert Warning("39", "土砂災害", 50, "発表").label == "土砂災害特別警報（警戒レベル5相当）"


def test_unknown_code_is_not_guessed():
    ws, _ = active_for([_report("2026-07-01T10:00:00+09:00", [{"code": "99", "status": "発表"}])], "2121200")
    assert ws[0].label == "不明な種別（code=99）"
