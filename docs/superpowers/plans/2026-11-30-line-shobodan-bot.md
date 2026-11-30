# 消防団LINE連絡 → Googleカレンダー登録Bot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 本人が1対1トークに転送した消防団の連絡をClaudeで構造化し、Googleカレンダーに予定と【要返信】予定を作成・更新して、LINEで結果を返信するAWS Lambdaアプリ。

**Architecture:** 受信用Lambda(関数URL)が署名検証・本人確認・重複排除をして、メッセージをDynamoDBに一時保存し、処理用Lambdaを非同期で起動する。処理用Lambdaは同時実行数1で動き、約10秒待ってから溜まったメッセージをまとめてClaudeで抽出し、DynamoDBのイベント記録とマージしてGoogleカレンダーに反映し、LINEに返信する。純粋なロジック(マージ・描画)はI/Oから分けてテストする。

**Tech Stack:** Python 3.13 (Lambda runtime `python3.13`), anthropic SDK, google-api-python-client + google-auth, boto3, AWS SAM, pytest, moto(DynamoDBモック)。

**Spec:** `docs/superpowers/specs/2026-11-30-line-shobodan-bot-design.md`

## Global Constraints

- 新規パッケージは `line_bot/`(`bosai-mcp/` と同じく独立)。パッケージ名は `shobodan_bot`、`line_bot/src/shobodan_bot/`。
- タイムゾーンは `Asia/Tokyo` 固定。「今日」は常に引数で注入する(テストのため)。
- Googleのスコープは `https://www.googleapis.com/auth/calendar.events` だけ。
- 秘密情報(LINE チャネルシークレット / アクセストークン、Anthropic APIキー、Google client_id / client_secret / refresh_token)はSSMの SecureString から読む。コードやリポジトリに置かない。
- 環境変数は `OWNER_LINE_USER_ID`、`CALENDAR_ID`(既定 `primary`)、`LINE_GROUP_NAME`、`TABLE_NAME`、`SSM_PREFIX`(既定 `/shobodan-bot/`)、`CLAUDE_MODEL`、`WORKER_FUNCTION_NAME`。
- Claudeは原文にない値を推測しない。不明な項目は null にする。
- 文言は設計書のとおりにする: `【要返信】`、`【中止】`、`【延期・日程未定】`、`回答方法: LINEグループ「{group}」の投票で回答`、`—— 元の連絡 ——`、`📅 登録しました:`、`🔁 更新:`。
- テストは外部(LINE、Claude、Google)へ通信しない。
- コミットメッセージの末尾にはセッションの指示にある Co-Authored-By と Claude-Session の行を付ける。

## Review Focus

1. **年をまたぐ日付**(12月に「1/5 出初式」と届く)→ 翌年の1/5になること。Task 2 の `normalize_year` のテストで押さえる。
2. **同じ連絡を2回転送**→ 予定は増えず、説明欄の元の連絡も重複しないこと。Task 2 の `merge_event` のテストで押さえる。
3. **Claudeが存在しない `event_key` を返す**→ 新規として扱い、落ちないこと。Task 6 のテストで押さえる。
4. **1通の中で一部の予定だけGoogle APIがエラー**→ 他の予定は反映され、返信に `⚠️` 付きで失敗が出ること。Task 6 のテストで押さえる。
5. **終了時刻が集合時刻より前、または同じ**(読み違い)→ 終了時刻を捨てて集合+1時間で登録すること。Task 4 のテストで押さえる。

---

## File Structure

```
line_bot/
  pyproject.toml
  template.yaml              # AWS SAM
  README.md                  # 初期設定とデプロイ手順
  src/shobodan_bot/
    __init__.py
    config.py                # Settings(環境変数 + SSM)
    line_api.py              # 署名検証、受信イベント抽出、reply/push
    model.py                 # ExtractedEvent / EventRecord、マージ、タイトル・説明欄の描画
    extract.py               # Claude呼び出し(tool use)と結果のパース
    gcal_client.py           # refresh tokenからのCalendar操作
    repo.py                  # DynamoDB(イベント、受信バッファ、重複排除)
    processor.py             # 1バッチ分の処理(抽出→マージ→カレンダー→返信文)
    handlers.py              # receiver_handler / worker_handler
  tests/
    conftest.py
    test_line_api.py
    test_model.py
    test_extract.py
    test_gcal_client.py
    test_repo.py
    test_processor.py
    test_handlers.py
```

---

### Task 1: パッケージの雛形・設定・LINE受信

**Files:**
- Create: `line_bot/pyproject.toml`, `line_bot/src/shobodan_bot/__init__.py`, `config.py`, `line_api.py`, `line_bot/tests/conftest.py`, `line_bot/tests/test_line_api.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Settings: line_channel_secret: str; line_access_token: str; anthropic_api_key: str; google_client_id: str; google_client_secret: str; google_refresh_token: str; owner_user_id: str; calendar_id: str; group_name: str; table_name: str; claude_model: str; worker_function_name: str`
  - `def load_settings(ssm=None) -> Settings`: SSM名は `{SSM_PREFIX}line/channel_secret`、`line/access_token`、`anthropic/api_key`、`google/client_id`、`google/client_secret`、`google/refresh_token`。`WithDecryption=True`。モジュール内でキャッシュする。
  - `@dataclass(frozen=True) class Incoming: webhook_event_id: str; text: str | None; reply_token: str; received_at: datetime`(`text is None` はテキスト以外)
  - `def verify_signature(body: bytes, signature: str, secret: str) -> bool`(HMAC-SHA256 → base64、`hmac.compare_digest`)
  - `def parse_events(payload: dict, owner_user_id: str) -> list[Incoming]`: `type=="message"` かつ `source.type=="user"` かつ `source.userId==owner` のものだけ。`timestamp`(ms)をAsia/Tokyoのdatetimeにする。
  - `class LineClient: __init__(self, access_token: str, http=None)`、`reply(self, reply_token: str, text: str) -> bool`(成功ならTrue、400ならFalse)、`push(self, user_id: str, text: str) -> None`。メッセージは5000文字で切る。

- [ ] **Step 1: pyproject を作る。** 依存は `anthropic>=0.40`、`google-api-python-client`、`google-auth`、`requests`。dev group は `pytest>=8`、`moto[dynamodb]>=5`、`boto3`。`requires-python = ">=3.12"`。`[tool.pytest.ini_options] pythonpath=["src"]`。ビルドは hatchling(bosai-mcp と同じ)。
- [ ] **Step 2: 失敗するテストを書く**

```python
def test_verify_signature_accepts_valid():
    body = b'{"events":[]}'
    sig = base64.b64encode(hmac.new(b"sec", body, hashlib.sha256).digest()).decode()
    assert verify_signature(body, sig, "sec") is True
    assert verify_signature(body, sig, "other") is False

def test_parse_events_keeps_only_owner_messages():
    payload = {"events": [
        msg_event("U_OWNER", "text", "訓練です", eid="e1"),
        msg_event("U_OTHER", "text", "x", eid="e2"),
        {**msg_event("U_OWNER", "text", "y", eid="e3"), "source": {"type": "group", "groupId": "G", "userId": "U_OWNER"}},
        {"type": "follow", "source": {"type": "user", "userId": "U_OWNER"}, "webhookEventId": "e4"},
    ]}
    got = parse_events(payload, "U_OWNER")
    assert [i.webhook_event_id for i in got] == ["e1"]
    assert got[0].text == "訓練です"

def test_parse_events_non_text_has_none_text():
    got = parse_events({"events": [msg_event("U_OWNER", "sticker", None, eid="e5")]}, "U_OWNER")
    assert got[0].text is None
```

`msg_event` ヘルパーは `conftest.py` に置く(`timestamp` は `1764460800000` 固定)。

- [ ] **Step 3: 失敗することを確認する。** `cd line_bot && uv run pytest tests/test_line_api.py -v` → ImportError になる。
- [ ] **Step 4: `config.py` と `line_api.py` を実装する。**
- [ ] **Step 5: 成功することを確認する。** 同じコマンドで PASS になる。
- [ ] **Step 6: コミット** `feat(line_bot): パッケージ雛形とLINE受信処理`

---

### Task 2: イベントモデル・マージ・描画(純粋ロジック)

**Files:**
- Create: `line_bot/src/shobodan_bot/model.py`, `line_bot/tests/test_model.py`

**Interfaces:**
- Produces:
  - `@dataclass class Rsvp: required: bool; deadline: date | None`
  - `@dataclass class ExtractedEvent: event_key: str | None; status: Literal["active","cancelled","postponed"]; postponed_to: date | None; series: str | None; title: str; date: date | None; meeting_time: time | None; end: time | None; meeting_place: str | None; timeline: list[tuple[str, str]]; belongings: list[str]; notes: list[str]; rsvp: Rsvp | None; unknown_fields: list[str]`
  - `@dataclass class EventRecord`: ExtractedEvent の項目(`event_key` 以外)に加えて `id: str`(uuid4 hex)、`sources: list[tuple[datetime, str]]`、`gcal_event_id: str | None`、`gcal_rsvp_event_id: str | None`、`moved_from: date | None`、`deleted_in_calendar: bool = False`
  - `def normalize_year(d: date, today: date) -> date`: `d` が `today` より60日以上前なら、年を+1する。
  - `def new_record(ex: ExtractedEvent, source: tuple[datetime, str]) -> EventRecord`
  - `def merge_event(rec: EventRecord, ex: ExtractedEvent, source: tuple[datetime, str]) -> tuple[EventRecord, list[str]]`: 変更点を日本語で列挙したリストを返す(例 `持ち物に「水筒」を追加`、`集合時刻を8:00に変更`、`中止`、`12/13に延期`)。
  - `def render_title(rec: EventRecord) -> str`
  - `def render_description(rec: EventRecord, group_name: str) -> str`
  - `def render_rsvp_title(recs: list[EventRecord], deadline: date) -> str`、`def render_rsvp_description(recs: list[EventRecord], group_name: str) -> str`

マージの規則(設計書 6.3):
- ex の値が None でない項目は上書きする。None なら前の値を残す。
- `belongings` と `notes` は追記する。順序は保ち、重複は除く。
- `timeline` は ex が空でなければ置き換える。
- `sources` は同じ本文があれば追加しない。
- `status=="postponed"` かつ `postponed_to` があれば、`moved_from=元のdate`、`date=postponed_to`、`status="active"` にする。
- `status=="cancelled"` は `rsvp=None` にする。

描画の形式は設計書 6.3 の説明欄の例に合わせる。日付は `M/D`、時刻は `H:MM`、元の連絡は `[M/D 受信] 本文`。中止なら先頭に `【中止】`、延期で日付未定なら `【延期・日程未定】` を付ける。延期で移動済みなら説明欄に `{M/D}から延期` を入れる。series があれば `title` に既に入っている前提で、そのまま使う(日目の表記はClaude側で付ける)。

- [ ] **Step 1: 失敗するテストを書く**

```python
TODAY = date(2026, 12, 10)

def test_normalize_year_rolls_january_forward():
    assert normalize_year(date(2026, 1, 5), TODAY) == date(2027, 1, 5)
    assert normalize_year(date(2026, 11, 30), TODAY) == date(2026, 11, 30)

def test_merge_appends_belongings_and_dedupes_sources():
    rec = new_record(ex(title="秋季訓練", date=date(2026,12,6), belongings=["活動服"]), (dt(11,20), "原文A"))
    rec, changes = merge_event(rec, ex(belongings=["活動服", "水筒"]), (dt(11,22), "原文B"))
    assert rec.belongings == ["活動服", "水筒"]
    assert changes == ["持ち物に「水筒」を追加"]
    rec, changes = merge_event(rec, ex(), (dt(11,23), "原文B"))
    assert [s for _, s in rec.sources] == ["原文A", "原文B"]
    assert changes == []

def test_merge_keeps_values_when_new_is_none():
    rec = new_record(ex(title="秋季訓練", date=date(2026,12,6), meeting_time=time(8,30), meeting_place="公民館"), (dt(11,20), "A"))
    rec, _ = merge_event(rec, ex(meeting_place=None), (dt(11,21), "B"))
    assert rec.meeting_place == "公民館" and rec.meeting_time == time(8,30)

def test_cancel_sets_title_prefix_and_clears_rsvp():
    rec = new_record(ex(title="秋季訓練", date=date(2026,12,6), rsvp=Rsvp(True, date(2026,11,25))), (dt(11,20), "A"))
    rec, changes = merge_event(rec, ex(status="cancelled"), (dt(11,24), "中止です"))
    assert render_title(rec) == "【中止】秋季訓練"
    assert rec.rsvp is None and changes == ["中止"]

def test_postpone_with_date_moves_event():
    rec = new_record(ex(title="秋季訓練", date=date(2026,11,30)), (dt(11,20), "A"))
    rec, changes = merge_event(rec, ex(status="postponed", postponed_to=date(2026,12,13)), (dt(11,28), "延期"))
    assert rec.date == date(2026,12,13) and rec.status == "active"
    assert "11/30から延期" in render_description(rec, "○○分団")
    assert changes == ["12/13に延期"]

def test_postpone_without_date_marks_title():
    rec = new_record(ex(title="秋季訓練", date=date(2026,11,30)), (dt(11,20), "A"))
    rec, _ = merge_event(rec, ex(status="postponed"), (dt(11,28), "延期、日程未定"))
    assert render_title(rec) == "【延期・日程未定】秋季訓練"

def test_render_description_layout():
    rec = new_record(ex(title="秋季訓練", date=date(2026,12,6), meeting_time=time(8,30), meeting_place="○○公民館前",
                        timeline=[("08:30","集合・点呼"),("09:00","放水訓練")], belongings=["活動服","ヘルメット"],
                        notes=["雨天時は座学"], rsvp=Rsvp(True, date(2026,11,25))), (dt(11,20), "原文"))
    d = render_description(rec, "○○分団")
    assert d.splitlines()[0] == "🚒 秋季訓練"
    assert "集合: 8:30 ○○公民館前" in d
    assert "■ 持ち物\n活動服、ヘルメット" in d
    assert "LINEグループ「○○分団」の投票で回答(11/25締切)" in d
    assert d.rstrip().endswith("[11/20 受信] 原文")

def test_render_description_rsvp_unknown_deadline():
    rec = new_record(ex(title="X", date=date(2026,12,6), rsvp=Rsvp(True, None)), (dt(11,20), "A"))
    assert "締切不明・要確認" in render_description(rec, "○○分団")

def test_rsvp_title_and_description_for_multiple_events():
    a = new_record(ex(title="訓練", date=date(2026,12,6)), (dt(11,20),"A"))
    b = new_record(ex(title="機械点検", date=date(2026,12,14)), (dt(11,20),"A"))
    assert render_rsvp_title([a], date(2026,11,25)) == "【要返信】訓練の参加可否(11/25締切)"
    assert render_rsvp_title([a, b], date(2026,11,25)) == "【要返信】訓練ほか1件の参加可否(11/25締切)"
    desc = render_rsvp_description([a, b], "○○分団")
    assert desc.splitlines()[0] == "回答方法: LINEグループ「○○分団」の投票で回答"
    assert "12/6 訓練" in desc and "12/14 機械点検" in desc
```

`ex(**kw)` と `dt(month, day)` のヘルパーはテストファイル内に置く(`ex` は全項目を None / 空にした既定値を使う)。

- [ ] **Step 2: 失敗することを確認する。** `uv run pytest tests/test_model.py -v` → FAIL になる。
- [ ] **Step 3: `model.py` を実装する。**
- [ ] **Step 4: 成功することを確認する。** PASS になる。
- [ ] **Step 5: コミット** `feat(line_bot): イベントのマージと説明欄の描画`

---

### Task 3: Claudeによる抽出

**Files:**
- Create: `line_bot/src/shobodan_bot/extract.py`, `line_bot/tests/test_extract.py`

**Interfaces:**
- Consumes: Task 2 の `ExtractedEvent`、`Rsvp`、`EventRecord`
- Produces:
  - `@dataclass class Extraction: is_notice: bool; events: list[ExtractedEvent]`
  - `TOOL: dict`: tool名は `record_shobodan_notice`。input_schema は設計書 6.2 のJSON(`events` 配列。`date` は `YYYY-MM-DD`、時刻は `HH:MM`、`timeline` は `{time, what}` の配列)。
  - `def build_prompt(texts: list[tuple[datetime, str]], today: date, existing: list[EventRecord]) -> str`: 今日の日付(曜日付き)、既存イベント(`id / date / title / status`)、受信テキストを `[M/D H:MM 受信]` 区切りで並べる。規則として次を明記する: 推測禁止(不明は null)、数日続く活動は日ごとに分けてタイトルを `名前(n/N日目)` にする、続報なら既存の `id` を `event_key` に入れる、中止・延期の判定、年の省略は今日を基準に解釈する。
  - `def parse_tool_input(data: dict) -> Extraction`: 不正な日付や時刻の文字列は None にして `unknown_fields` に追加する。例外は投げない。
  - `def extract(client, model: str, texts, today, existing) -> Extraction`: `client.messages.create(model=model, max_tokens=4096, tools=[TOOL], tool_choice={"type":"tool","name":TOOL["name"]}, messages=[...])` を呼ぶ。最初の `tool_use` ブロックの `input` を `parse_tool_input` に渡す。

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_parse_tool_input_multi_events():
    got = parse_tool_input({"is_shobodan_notice": True, "events": [
        {"event_key": None, "status": "active", "title": "年末夜警(1/2日目)", "date": "2026-12-29", "meeting_time": "19:00",
         "belongings": ["懐中電灯"], "rsvp": {"required": True, "deadline": "2026-12-20"}},
        {"event_key": "abc", "status": "cancelled", "title": "訓練", "date": "2026-12-06"}]})
    assert got.is_notice and len(got.events) == 2
    assert got.events[0].meeting_time == time(19, 0) and got.events[0].rsvp.deadline == date(2026,12,20)
    assert got.events[1].event_key == "abc" and got.events[1].status == "cancelled"

def test_parse_tool_input_bad_values_become_unknown():
    got = parse_tool_input({"is_shobodan_notice": True, "events": [{"title": "X", "date": "12月頃", "meeting_time": "朝"}]})
    e = got.events[0]
    assert e.date is None and e.meeting_time is None
    assert {"date", "meeting_time"} <= set(e.unknown_fields)

def test_build_prompt_contains_today_existing_and_texts():
    rec = make_record(id="r1", title="秋季訓練", date=date(2026,12,6))
    p = build_prompt([(datetime(2026,11,30,9,0), "持ち物追加: 水筒")], date(2026,11,30), [rec])
    assert "2026-11-30(月)" in p and "r1" in p and "秋季訓練" in p and "持ち物追加: 水筒" in p

def test_extract_calls_forced_tool():
    client = FakeAnthropic(tool_input={"is_shobodan_notice": False, "events": []})
    got = extract(client, "m", [(datetime(2026,11,30,9), "こんにちは")], date(2026,11,30), [])
    assert got.is_notice is False
    assert client.last_kwargs["tool_choice"] == {"type": "tool", "name": "record_shobodan_notice"}
```

- [ ] **Step 2: 失敗することを確認する。** `uv run pytest tests/test_extract.py -v` → FAIL になる。
- [ ] **Step 3: `extract.py` を実装する。** モデルの既定値は、実装時に claude-api スキルで現行のモデルIDと料金を確認して決める。抽出用途なのでコストの低い上位モデルを選び、`CLAUDE_MODEL` で上書きできるようにする。
- [ ] **Step 4: 成功することを確認する。** PASS になる。
- [ ] **Step 5: 手動確認用のスクリプトを書く。** `line_bot/scripts/try_extract.py <txtファイル>` で実際のAPIを呼び、抽出結果を表示する。`line_bot/samples/` にサンプル連絡文を5件置く(新規、続報、持ち物のみ、月間予定+夜警、無関係)。テストからは呼ばない。
- [ ] **Step 6: コミット** `feat(line_bot): Claudeによる連絡の構造化抽出`

---

### Task 4: Googleカレンダー操作

**Files:**
- Create: `line_bot/src/shobodan_bot/gcal_client.py`, `line_bot/tests/test_gcal_client.py`

**Interfaces:**
- Consumes: Task 2 の `EventRecord`、`render_title`、`render_description`
- Produces:
  - `class GoogleAuthExpired(Exception)`: `RefreshError`(invalid_grant)をこれに変換する。
  - `class Calendar: __init__(self, service, calendar_id: str)`、`@classmethod from_refresh_token(cls, client_id, client_secret, refresh_token, calendar_id) -> Calendar`
  - `def build_event_body(rec: EventRecord, group_name: str) -> dict`(モジュール関数): `meeting_time` が None なら終日(`date`、終了は翌日)。そうでなければ `dateTime` + `timeZone: Asia/Tokyo`。`end` が None、または `meeting_time` 以前なら集合+1時間にする。
  - `def build_allday_body(title: str, description: str, day: date) -> dict`
  - `Calendar.upsert(self, event_id: str | None, body: dict) -> str | None`: id が None なら insert して新しいidを返す。あれば patch する。patch が 404/410、または取得した予定の `status=="cancelled"` なら None を返す(本人が削除した扱い)。
  - `Calendar.delete(self, event_id: str) -> None`(404/410は無視する)

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_body_timed_with_end():
    b = build_event_body(rec(date=date(2026,12,6), meeting_time=time(8,30), end=time(11,30)), "○○分団")
    assert b["start"] == {"dateTime": "2026-12-06T08:30:00", "timeZone": "Asia/Tokyo"}
    assert b["end"]["dateTime"] == "2026-12-06T11:30:00"

def test_body_end_before_start_falls_back_to_one_hour():
    b = build_event_body(rec(date=date(2026,12,6), meeting_time=time(8,30), end=time(8,0)), "g")
    assert b["end"]["dateTime"] == "2026-12-06T09:30:00"

def test_body_allday_when_no_time():
    b = build_event_body(rec(date=date(2026,12,6)), "g")
    assert b["start"] == {"date": "2026-12-06"} and b["end"] == {"date": "2026-12-07"}

def test_upsert_insert_then_patch_and_deleted_returns_none():
    svc = FakeService()
    cal = Calendar(svc, "primary")
    eid = cal.upsert(None, {"summary": "a"})
    assert eid == "new1"
    assert cal.upsert("new1", {"summary": "b"}) == "new1"
    svc.fail_patch_with(410)
    assert cal.upsert("new1", {"summary": "c"}) is None
```

`FakeService` はテストファイル内に置く。`events().insert/patch/get/delete(...).execute()` を記録する。

- [ ] **Step 2: 失敗することを確認する。** `uv run pytest tests/test_gcal_client.py -v` → FAIL になる。
- [ ] **Step 3: `gcal_client.py` を実装する。** `google.oauth2.credentials.Credentials(token=None, refresh_token=..., client_id=..., client_secret=..., token_uri="https://oauth2.googleapis.com/token", scopes=[...])` を使う。
- [ ] **Step 4: 成功することを確認する。** PASS になる。
- [ ] **Step 5: コミット** `feat(line_bot): Googleカレンダー作成・更新`

---

### Task 5: DynamoDBリポジトリ

**Files:**
- Create: `line_bot/src/shobodan_bot/repo.py`, `line_bot/tests/test_repo.py`

**Interfaces:**
- Consumes: Task 2 の `EventRecord`
- Produces(テーブルは `pk` 文字列のみ、TTL属性 `ttl`):
  - `class Repo: __init__(self, table)`
  - `claim_webhook(self, webhook_event_id: str, now: datetime) -> bool`: `WEBHOOK#{id}` を `attribute_not_exists(pk)` で書く。TTLは7日。初回だけTrueを返す。
  - `buffer_message(self, owner: str, received_at: datetime, text: str, reply_token: str) -> None`: `PENDING#{owner}#{iso}#{uuid}`。TTLは1日。
  - `drain_pending(self, owner: str) -> list[tuple[datetime, str, str]]`: `begins_with(pk, "PENDING#{owner}#")` をscanして、受信時刻順に返し、削除する。件数が少ないのでscanで良い。
  - `save_event(self, rec: EventRecord) -> None`、`list_relevant_events(self, today: date) -> list[EventRecord]`: date が `today-7日` 以降のもの、または date が None のもの。`deleted_in_calendar` のものは除く。
  - `get_event(self, id: str) -> EventRecord | None`
  - EventRecord ⇔ DynamoDB item の変換は、日付・時刻をISO文字列にして行う。

- [ ] **Step 1: 失敗するテストを書く(moto `mock_aws`)**

```python
def test_claim_webhook_only_once(repo):
    assert repo.claim_webhook("e1", NOW) is True
    assert repo.claim_webhook("e1", NOW) is False

def test_buffer_and_drain_in_order(repo):
    repo.buffer_message("U", datetime(2026,11,30,9,0,5), "B", "t2")
    repo.buffer_message("U", datetime(2026,11,30,9,0,1), "A", "t1")
    assert [t for _, t, _ in repo.drain_pending("U")] == ["A", "B"]
    assert repo.drain_pending("U") == []

def test_event_roundtrip_and_relevance(repo):
    old = make_record(id="old", date=date(2026,11,1)); new = make_record(id="new", date=date(2026,12,6)); tbd = make_record(id="tbd", date=None)
    for r in (old, new, tbd): repo.save_event(r)
    assert {r.id for r in repo.list_relevant_events(date(2026,11,30))} == {"new", "tbd"}
    assert repo.get_event("new") == new
```

- [ ] **Step 2: 失敗することを確認する。** `uv run pytest tests/test_repo.py -v` → FAIL になる。
- [ ] **Step 3: `repo.py` を実装する。**
- [ ] **Step 4: 成功することを確認する。** PASS になる。
- [ ] **Step 5: コミット** `feat(line_bot): DynamoDBリポジトリ`

---

### Task 6: バッチ処理(processor)

**Files:**
- Create: `line_bot/src/shobodan_bot/processor.py`, `line_bot/tests/test_processor.py`

**Interfaces:**
- Consumes: Task 2〜5 の全部
- Produces:
  - `@dataclass class Deps: repo: Repo; calendar: Calendar; extract: Callable[[list[tuple[datetime,str]], date, list[EventRecord]], Extraction]; group_name: str`
  - `def process_batch(deps: Deps, texts: list[tuple[datetime, str]], today: date) -> str`: LINEに返す返信文を返す。

処理の流れ:
1. 既存イベントを取得して `extract` を呼ぶ。`is_notice` が False なら `消防団の連絡として読み取れませんでした` を返す。
2. 各 ExtractedEvent について:
   - date を `normalize_year` で直す。
   - event_key が既存のidなら merge、そうでなければ(存在しないidも含めて)new_record にする。
   - 原文は、バッチ内のテキストを結合したものを1件の source にする。
3. date が None なら保存だけして、行に `⚠️ 日時が読み取れませんでした: {title}` を出す。
4. date があれば `calendar.upsert` する。None が返ったら `deleted_in_calendar=True` にして `⚠️ 『{title}』はカレンダーで削除されているため更新しませんでした` を出す。
5. 【要返信】予定:
   - `rsvp.required` かつ締切ありのイベントを、締切日ごとにまとめる。
   - 1つの終日予定を upsert し、その id を全メンバーの `gcal_rsvp_event_id` に入れる。
   - 中止になったイベントに `gcal_rsvp_event_id` があり、そのidを他に使うイベントが残っていなければ、`calendar.delete` する。
6. 1イベントの処理中に例外が出ても(`GoogleAuthExpired` 以外)、他のイベントの処理は続ける。行に `⚠️ 『{title}』の登録に失敗しました` を出す。`GoogleAuthExpired` は上に投げる。
7. 返信の形式(1予定1行):
   - 新規: `📅 登録しました: 12/6(土) 8:30 秋季訓練 @○○公民館前 / 持ち物4点 / 【要返信】11/25締切`
   - 更新: `🔁 更新: 『秋季訓練(12/6)』 持ち物に「水筒」を追加`(変更点は `、` で繋ぐ。変更が無ければ `変更なし`)
   - unknown_fields に `end` があれば ` ⚠️ 終了時刻は不明` を付ける(他の項目も同様に、日本語のラベルで出す)。

- [ ] **Step 1: 失敗するテストを書く**(`FakeCalendar` は `upsert` / `delete` を記録し、指定したidで None を返したり例外を投げたりできる。Repo は moto で動かす)

```python
def test_new_event_creates_calendar_and_rsvp(deps):
    deps.extract = fixed(Extraction(True, [ex(title="秋季訓練", date=date(2026,12,6), meeting_time=time(8,30),
        meeting_place="○○公民館前", belongings=["a","b","c","d"], rsvp=Rsvp(True, date(2026,11,25)))]))
    msg = process_batch(deps, [(NOW, "原文")], TODAY)
    assert msg == "📅 登録しました: 12/6(土) 8:30 秋季訓練 @○○公民館前 / 持ち物4点 / 【要返信】11/25締切"
    assert len(deps.calendar.inserted) == 2

def test_followup_updates_existing(deps, saved_record):
    deps.extract = fixed(Extraction(True, [ex(event_key=saved_record.id, belongings=["水筒"])]))
    msg = process_batch(deps, [(NOW, "水筒も")], TODAY)
    assert msg.startswith("🔁 更新: 『秋季訓練(12/6)』") and "水筒" in msg
    assert deps.calendar.inserted == []

def test_unknown_event_key_treated_as_new(deps):
    deps.extract = fixed(Extraction(True, [ex(event_key="nope", title="X", date=date(2026,12,6))]))
    assert process_batch(deps, [(NOW, "t")], TODAY).startswith("📅 登録しました")

def test_partial_failure_continues(deps):
    deps.calendar.raise_on_title("B")
    deps.extract = fixed(Extraction(True, [ex(title="A", date=date(2026,12,6)), ex(title="B", date=date(2026,12,7))]))
    lines = process_batch(deps, [(NOW, "t")], TODAY).splitlines()
    assert lines[0].startswith("📅") and lines[1] == "⚠️ 『B』の登録に失敗しました"

def test_cancel_removes_rsvp_event(deps, saved_record_with_rsvp):
    deps.extract = fixed(Extraction(True, [ex(event_key=saved_record_with_rsvp.id, status="cancelled")]))
    process_batch(deps, [(NOW, "中止")], TODAY)
    assert deps.calendar.deleted == [saved_record_with_rsvp.gcal_rsvp_event_id]

def test_shared_deadline_makes_one_rsvp_event(deps):
    r = Rsvp(True, date(2026,12,20))
    deps.extract = fixed(Extraction(True, [ex(title="年末夜警(1/2日目)", date=date(2026,12,29), rsvp=r),
                                          ex(title="年末夜警(2/2日目)", date=date(2026,12,30), rsvp=r)]))
    process_batch(deps, [(NOW, "t")], TODAY)
    rsvp_bodies = [b for b in deps.calendar.inserted if b["summary"].startswith("【要返信】")]
    assert len(rsvp_bodies) == 1

def test_not_notice(deps):
    deps.extract = fixed(Extraction(False, []))
    assert process_batch(deps, [(NOW, "雑談")], TODAY) == "消防団の連絡として読み取れませんでした"

def test_missing_date_saved_not_registered(deps):
    deps.extract = fixed(Extraction(True, [ex(title="新年会")]))
    assert process_batch(deps, [(NOW, "t")], TODAY) == "⚠️ 日時が読み取れませんでした: 新年会"
    assert deps.calendar.inserted == []
```

- [ ] **Step 2: 失敗することを確認する。** `uv run pytest tests/test_processor.py -v` → FAIL になる。
- [ ] **Step 3: `processor.py` を実装する。**
- [ ] **Step 4: 成功することを確認する。** PASS になる。
- [ ] **Step 5: コミット** `feat(line_bot): 受信バッチの処理と返信文`

---

### Task 7: Lambdaハンドラ・SAMテンプレート・README

**Files:**
- Create: `line_bot/src/shobodan_bot/handlers.py`, `line_bot/template.yaml`, `line_bot/README.md`, `line_bot/tests/test_handlers.py`
- Modify: ルートの `README.md`(LINE Botの節とリンクを追加)

**Interfaces:**
- Consumes: Task 1〜6 の全部
- Produces:
  - `def receiver_handler(event: dict, context) -> dict`: 関数URLのイベントを受け取る(`isBase64Encoded` を考慮して body を bytes にし、ヘッダは小文字の `x-line-signature`)。処理の順番は、署名NGなら `{"statusCode": 401}` を返す → `parse_events` → 各件 `claim_webhook` → テキスト以外には `テキストのみ対応です。投票の場合は告知文を転送してください` を即時に reply する → テキストは `buffer_message` → バッファに1件でも入れたら、処理用Lambdaを `InvocationType="Event"` で起動する → `{"statusCode": 200}` を返す。
  - `def worker_handler(event: dict, context) -> None`: `time.sleep(10)` → `drain_pending`。空なら終了する(先に起動された処理用Lambdaがまとめて処理済みの場合)。空でなければ `process_batch` を呼び、最後のメッセージの reply_token で `reply` する。False なら `push` に切り替える。`GoogleAuthExpired` のときは `⚠️ Googleの再認証が必要です。READMEの「Googleトークンの再登録」を参照してください` を push する。
  - 依存の組み立て(`load_settings`、boto3、anthropic、Calendar)は `_build_deps()` にまとめる。テストでは monkeypatch で置き換える。

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_receiver_rejects_bad_signature(app):
    assert receiver_handler(url_event(b'{"events":[]}', sig="bad"), None)["statusCode"] == 401

def test_receiver_buffers_text_and_invokes_worker_once(app):
    body = payload([msg_event("U_OWNER","text","訓練", eid="e1"), msg_event("U_OWNER","text","持ち物", eid="e2")])
    assert receiver_handler(url_event(body, sig=sign(body)), None)["statusCode"] == 200
    assert len(app.repo.drain_pending("U_OWNER")) == 2
    assert app.lambda_client.invocations == 1

def test_receiver_ignores_redelivery(app):
    body = payload([msg_event("U_OWNER","text","訓練", eid="e1")])
    receiver_handler(url_event(body, sig=sign(body)), None); receiver_handler(url_event(body, sig=sign(body)), None)
    assert len(app.repo.drain_pending("U_OWNER")) == 1

def test_receiver_non_text_replies_notice(app):
    body = payload([msg_event("U_OWNER","sticker",None, eid="e3")])
    receiver_handler(url_event(body, sig=sign(body)), None)
    assert app.line.replies[-1][1].startswith("テキストのみ対応です")

def test_worker_falls_back_to_push(app):
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok"); app.line.reply_ok = False
    app.process_result = "📅 登録しました: ..."
    worker_handler({}, None)
    assert app.line.pushes == [("U_OWNER", "📅 登録しました: ...")]

def test_worker_auth_expired_pushes_notice(app):
    app.repo.buffer_message("U_OWNER", NOW, "訓練", "tok"); app.process_raises = GoogleAuthExpired()
    worker_handler({}, None)
    assert "Googleの再認証が必要です" in app.line.pushes[-1][1]
```

`app` フィクスチャは `_build_deps` を置き換え、`time.sleep` を no-op にする。

- [ ] **Step 2: 失敗することを確認する。** `uv run pytest tests/test_handlers.py -v` → FAIL になる。
- [ ] **Step 3: `handlers.py` を実装する。**
- [ ] **Step 4: 成功することを確認する。** PASS になる。
- [ ] **Step 5: `template.yaml` を書く。** 内容は次のとおり。
  - `ReceiverFunction`: `FunctionUrlConfig: AuthType: NONE`、Timeout 10s
  - `WorkerFunction`: `ReservedConcurrentExecutions: 1`、Timeout 120s、`EventInvokeConfig MaximumRetryAttempts: 0`
  - DynamoDB `Table`: PAY_PER_REQUEST、`pk` (S)、TTL `ttl`
  - IAM: SSM `GetParameter`(`${SSM_PREFIX}*`)、KMS Decrypt(aws/ssm)、DynamoDB CRUD、Receiver から Worker への `lambda:InvokeFunction`
  - CloudWatch LogGroup は保持期間14日
  - Parameters: `OwnerLineUserId`、`LineGroupName`、`CalendarId`、`ClaudeModel`
  - Outputs: 関数URL
  - `sam validate --lint` が通ることを確認する(samが無い環境では `cfn-lint` で確認する)。
- [ ] **Step 6: `line_bot/README.md` を書く。** 内容は次のとおり。
  1. 全体像の図
  2. LINE Developers でプロバイダとMessaging APIチャネルを作る。応答メッセージとあいさつメッセージをオフにし、Webhookをオンにする。チャネルシークレットとアクセストークンを取得する。
  3. 本人の userId を取得する(チャネル基本設定の「あなたのユーザーID」)。
  4. Google Cloud で OAuth同意画面を「本番環境」に公開する。ルートの `day-agent` で作った `data/token.json` から refresh_token、client_id、client_secret を取り出す。
  5. Anthropic APIキーを作る。
  6. `aws ssm put-parameter --type SecureString` で6つを登録する(コマンド例)。
  7. `sam build && sam deploy --guided`
  8. 出力された関数URLをWebhook URLに設定し、「検証」を押す。
  9. Botを友だち追加して、連絡を転送して試す。投票を転送したら何が起きるかも確認する。
  10. AWS Budgetsで月100円のアラートを作る。
  11. Googleトークンの再登録手順。
  12. 費用の目安。
- [ ] **Step 7: ルートの `README.md` に、`line_bot/README.md` へのリンクを付けた短い節を追加する。**
- [ ] **Step 8: 全テストを実行する。** `cd line_bot && uv run pytest -v` → all PASS になる。
- [ ] **Step 9: コミット** `feat(line_bot): Lambdaハンドラ、SAMテンプレート、セットアップ手順`

---

### Task 8: 実機確認(本人のアカウント準備後)

ここは本人のAWS、LINE、Google、Anthropicのアカウントが揃ってから行う。コードは書かない。

- [ ] `scripts/try_extract.py` で `samples/` の5件を実際のAPIに通し、抽出結果が設計書どおりかを確認する(不明は null、夜警は日ごとに分かれる、無関係は `is_notice=false`)。
- [ ] デプロイして、実際の連絡を1件転送する。カレンダーの予定、説明欄、【要返信】予定、LINEの返信を確認する。
- [ ] 続報、中止、複数件の同時転送、投票の転送を1回ずつ試す。転送されたテキストに元の送信者名や日時が付くかを記録し、必要ならプロンプトを調整する。
