# jma-bosai-mcp

日本の災害・天気・雨雲レーダーを Claude から無料で見るための MCP サーバー。
データ源は気象庁 bosai JSON と P2P地震情報（有料API・既製MCPは不使用）。

| ツール | 内容 | 状態 |
|---|---|---|
| `get_forecast(office="210000", area=None)` | 3日・週間予報、降水確率、気温 | ✅ |
| `get_warnings(city="2121200")` | 市町村の警報・注意報（新体系） | ✅ |
| `get_rain_nowcast(lat, lon)` | 現在〜60分先の降水強度(mm/h) | 未実装 |
| `get_recent_quakes(limit=5)` | 最近の地震（P2P→失敗時は気象庁一覧） | ✅ |

エンドポイントの調査結果は [docs/endpoints.md](docs/endpoints.md)。

## セットアップ

```bash
cd bosai-mcp
uv sync --group dev
uv run pytest
```

地点の座標はリポジトリに書かず、環境変数で渡します（`.env` は gitignore 済み）。

```bash
export HOME_LAT=...  HOME_LON=...
```

## 補足

- `get_forecast` の気温は府県の代表地点（美濃地方なら岐阜市）。東濃の気温ではありません。
  今日の最低気温は発表時点で過ぎているため出しません。
- `get_warnings` は `bosai/warning/data/r8/` の電文種別ごとの報をすべて合わせて、発表・継続中のものを出します。
  河川の氾濫（指定河川洪水予報）は別データでまだ対象外です。

## 出典・利用条件

出典: 気象庁（政府標準利用規約 第2.0版）、P2P地震情報。
bosai JSON は非公式で予告なく変わるため、読めないときは推測せず「取得できない」と返します。
