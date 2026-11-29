from jma_bosai_mcp.quakes import format_jma_list, format_p2p


def test_p2p_real(load):
    text = format_p2p(load("p2p_551.json"), 3)
    lines = [l for l in text.splitlines() if l.startswith("- ")]
    assert 1 <= len(lines) <= 3
    assert "最大震度" in lines[0] and "津波:" in lines[0]


def test_p2p_merges_followups():
    base = {"time": "2026/11/29 08:14:00", "maxScale": 10, "domesticTsunami": "None"}
    detail = {"earthquake": {**base, "hypocenter": {"name": "茨城県沖", "depth": 50, "magnitude": 3.4}},
              "issue": {"type": "DetailScale"}}
    prompt = {"earthquake": {**base, "hypocenter": {"name": "", "depth": -1, "magnitude": -1}},
              "issue": {"type": "ScalePrompt"}}
    text = format_p2p([detail, prompt], 5)
    assert text.count("\n- ") == 1
    assert "茨城県沖 / M3.4 / 深さ50km / 最大震度1 / 津波: なし" in text


def test_jma_list_real(load):
    text = format_jma_list(load("jma_quake_list.json"), 3)
    assert text.count("\n- ") <= 3 and "最大震度" in text
