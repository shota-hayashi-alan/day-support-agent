# エンドポイント調査メモ（2026-11-29 実データで確認）

bosai JSON は非公式・仕様書なし。予告なく変わる前提で、パース失敗時は「取得できない」と返す。
利用条件: 政府標準利用規約（第2.0版）。出力に「出典: 気象庁」。

## 疎通結果

| URL | 結果 |
|---|---|
| `bosai/forecast/data/forecast/210000.json` | 200（前セッションで構造確認済み） |
| `bosai/warning/data/warning/210000.json` | 200 だが **2026-05-22 で更新停止**（旧体系） |
| `bosai/warning/data/r8/210000.json` | 200、**本日 10:15 の報まで入っている（新体系・こちらを使う）** |
| `bosai/jmatile/data/nowc/targetTimes_N1.json` / `_N2.json` | 200 |
| `bosai/jmatile/data/nowc/{basetime}/none/{validtime}/surf/hrpns/{z}/{x}/{y}.png` | 200、256x256 RGBA PNG、z=4〜12 で取得可 |
| `api.p2pquake.net/v2/history?codes=551&limit=N` | 200 |
| `bosai/quake/data/list.json` | 200（約390KB。予備） |

## 警報: 更新が止まっていた件

2026年の防災気象情報見直し（警戒レベル連動の新体系）に合わせて、警報ページ
`https://www.jma.go.jp/bosai/warning/` の JS は次を読むように変わっていた（ページ内 JS を
`\uXXXX` デコードして確認）。

- `./data/r8/{office}.json` … 府県ごとの警報・注意報（r8 = 令和8年）
- `./data/r8/map.json` … 全国まとめ（約300報）
- `./data/r8/map_time.json` … `{"latestControlDatetime": ...}` 更新確認用
- `../warning_timeline/data/{office}.json` … 時系列（危険度の推移）
- `../flood/data/r8/flood_xml.json` … 指定河川洪水予報（氾濫）。別コード表

### `r8/{office}.json` の構造

配列。1要素 = 1報で、**電文種別 `dataTypeCode`（VPWW55〜61）ごとに分かれている**。
市町村の現況は、全要素の該当 `areaCode` の `kinds` を合わせて見る。

```jsonc
[{
  "reportDatetime": "2026-11-29T10:15:00+09:00",
  "infoType": "発表",
  "publishingOffice": "岐阜地方気象台",
  "headlineText": "注意報を解除します。",
  "dataTypeCode": "VPWW61",
  "warning": {
    "class10Items": [{"areaCode": "210010", "kinds": [{"code": "14", "status": "解除"}]}],
    "class20Items": [{"areaCode": "2121200", "kinds": [{"code": "14", "status": "解除"}]}]
  }
  // 任意: "offices", "notice"
}]
```

- `status`: `発表` / `継続` / `解除` / `発表警報・注意報はなし`（このとき `code` なし）
- `kinds[]` の任意フィールド: `properties`（例 `{"type":"風危険度","significancyPart":{"locals":[{"areaName":"陸上","code":"20"}]}}`）、`additions`
- 土岐市 = `2121200`（class20）、美濃地方 = `210010`（class10）

### 種別コード（警報ページ JS の対応表より）

レベル: 20=注意報(レベル2相当) / 30=警報(レベル3) / 40=危険警報(レベル4) / 50=特別警報(レベル5)

| 現象 | 注意報(20) | 警報(30) | 危険警報(40) | 特別警報(50) |
|---|---|---|---|---|
| 大雨 | 10 | 03 | 43 | 33 |
| 土砂災害 | 29 | 09 | 49 | 39 |
| 高潮 | 19 | 08 | 48 | 38 |
| 風（強風/暴風） | 15 | 05 | – | 35 |
| 風雪（風雪/暴風雪） | 13 | 02 | – | 32 |
| 雪（大雪） | 12 | 06 | – | 36 |
| 波浪 | 16 | 07 | – | 37 |

注意報のみ: 14 雷 / 17 融雪 / 20 濃霧 / 21 乾燥 / 22 なだれ / 23 低温 / 24 霜 / 25 着氷 / 26 着雪

氾濫（指定河川洪水予報、`flood_xml.json` 側、別テーブル）: 20,21,22=レベル2 / 30,31=レベル3 / 40,41=レベル4 / 51,53=レベル5
（20〜22 は上の濃霧・乾燥・なだれと番号が重なるので、テーブルを混ぜないこと）

旧体系にあった「洪水警報・注意報」は新体系では氾濫（河川単位）側に移ったとみられる。土岐川の扱いは要確認。

## 雨雲（ナウキャスト）

- `targetTimes_N1.json`: 実況。`basetime == validtime`、5分刻み
- `targetTimes_N2.json`: 予測。同じ `basetime` に対し `validtime` が +5〜+60分
- 要素は `hrpns`（と `hrpns_nd`）
- タイルは WebMercator の XYZ。**実在する最大ズームは 10**（`bosai/nowc/table/nowc.properties__*.xml` の `maxNativeZoom`）。z=10 で 1px ≒ 150m
- PNG はパレット形式。パレット = 透明2色 + 下の8色
- 凡例は `bosai/nowc/images/legend_jp_normal_hrpns.svg`

| 色 (RGB) | mm/h |
|---|---|
| 242,242,255 | 0〜1 |
| 160,210,255 | 1〜5 |
| 33,140,255 | 5〜10 |
| 0,65,255 | 10〜20 |
| 255,245,0（タイルでは 250,245,0） | 20〜30 |
| 255,153,0 | 30〜50 |
| 255,40,0 | 50〜80 |
| 180,0,104 | 80〜 |

## 地震

- P2P: `code=551`、`earthquake.maxScale`（10=震度1 … 70=震度7、45=5弱 等）、`hypocenter{name,depth,magnitude}`、`domesticTsunami`
- 気象庁 list.json: `anm`（震源名）, `mag`, `maxi`（最大震度）, `at`（発生時刻）
