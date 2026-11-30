# jma-bosai-mcp

日本の災害・天気・雨雲レーダーを Claude から無料で見るための MCP サーバー。
データ源は気象庁 bosai JSON と P2P地震情報（有料API・既製MCPは不使用）。
ツールを呼ぶたびにその場で取得します（連続呼び出し用に1〜5分だけキャッシュ）。

| ツール | 内容 |
|---|---|
| `get_forecast(office="210000", area=None)` | 3日予報（天気・降水確率・気温・風）と週間予報 |
| `get_warnings(city="2121200")` | 市町村の警報・注意報（2026年の新体系: 注意報/警報/危険警報/特別警報） |
| `get_rain_nowcast(lat=None, lon=None, step_minutes=10)` | 現在〜60分先の降水強度(mm/h)。地点省略時は `HOME_LAT` / `HOME_LON` |
| `get_recent_quakes(limit=5)` | 最近の地震（震源・M・最大震度・津波）。P2P が使えないときは気象庁の地震一覧 |

コードの例: 岐阜県 `210000`、美濃地方 `210010`、飛騨地方 `210020`、土岐市 `2121200`。
市町村コードは [気象庁の地域一覧](https://www.jma.go.jp/bosai/common/const/area.json) の `class20s`。

エンドポイントの調査結果は [docs/endpoints.md](docs/endpoints.md)。

## インストール

[uv](https://docs.astral.sh/uv/) が必要です。

```bash
git clone https://github.com/shota-hayashi-alan/day-support-agent.git
cd day-support-agent/bosai-mcp
uv sync
```

## Claude Desktop から使う

`claude_desktop_config.json`（macOS: `~/Library/Application Support/Claude/`、Windows: `%APPDATA%\Claude\`）に追加して、Claude Desktop を再起動します。

```json
{
  "mcpServers": {
    "jma-bosai": {
      "command": "/Users/あなた/.local/bin/uv",
      "args": ["--directory", "/path/to/day-support-agent/bosai-mcp", "run", "jma-bosai-mcp"],
      "env": { "HOME_LAT": "35.xxx", "HOME_LON": "137.xxx" }
    }
  }
}
```

- `command` は uv の絶対パスにします（Claude Desktop は シェルの PATH を読まないため）。`which uv` で確認できます。
- 地点の座標はこの設定ファイルにだけ書き、リポジトリには書きません。小数3桁（約100m）で十分です。

## Claude Code から使う

```bash
claude mcp add jma-bosai --scope user \
  -e HOME_LAT=35.xxx -e HOME_LON=137.xxx \
  -- uv --directory /path/to/day-support-agent/bosai-mcp run jma-bosai-mcp
```

`--scope user` にすると、どのプロジェクトからでも使えます。`claude mcp list` で接続を確認できます。

## スマホ（Claude Code のクラウドセッション）から使う

リポジトリ直下の `.mcp.json` と `.claude/settings.json` により、`day-support-agent` でクラウドセッションを始めると
`jma-bosai` が自動で読み込まれます。

- 環境は、気象庁・P2P地震情報への通信を許可した `day-support-agent` を選びます（Default では通信が拒否されます）
- 地点は、その環境の環境変数 `HOME_LAT` / `HOME_LON` に設定します（リポジトリには書きません）
- 初めてツールを使うときに許可を求められたら許可します

## 使い方の例

- 「土岐市に警報出てる？」→ `get_warnings`
- 「今日と明日の天気は？」→ `get_forecast(area="210010")`
- 「家のあたり、この1時間で雨降る？」→ `get_rain_nowcast`
- 「最近の地震は？」→ `get_recent_quakes`

## 開発

```bash
uv sync --group dev
uv run pytest
```

## 補足・制限

- `get_forecast` の気温は府県の代表地点（美濃地方なら岐阜市）。東濃の気温ではありません。
  今日の最低気温は発表時点で過ぎているため出しません。
- `get_warnings` は `bosai/warning/data/r8/` の電文種別ごとの報をすべて合わせて、発表・継続中のものを出します。
  河川の氾濫（指定河川洪水予報）は別データで対象外です。
- `get_rain_nowcast` はズーム10のタイルの1ピクセル（約150m四方）の色を、凡例の最も近い色で mm/h に換算します。
  レーダーの範囲外（データなし）も「降水なし」に見えます。
- bosai JSON は非公式で予告なく変わるため、読めないときは推測せず「取得できませんでした」と返します。

## 出典・利用条件

出典: 気象庁（政府標準利用規約 第2.0版）、P2P地震情報。
