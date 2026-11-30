# 消防団LINE連絡 → Googleカレンダー登録Bot

消防団のLINEグループに来た連絡を、自分専用のBotに**転送**すると、Claudeが内容を読み取ってGoogleカレンダーに登録します。

- イベントの予定を作ります。説明欄には集合場所・スケジュール・持ち物・注意事項・元の連絡が入ります。
- 参加可否の回答が必要なら、締切日に終日予定「【要返信】…」を作ります。回答方法は「LINEグループ『○○分団』の投票で回答」と書かれます。
- 続報(持ち物追加・時間変更)は既存の予定を更新します。中止は【中止】、日程未定の延期は【延期・日程未定】を付けて残します。
- 月間予定のように1通に複数のイベントがあっても、それぞれ登録します。数日続く活動は日ごとに分けて登録します。
- 登録・更新のたびに、Botが内容をLINEで返信します。

```
自分のLINE ──転送──▶ Bot(LINE公式アカウント)
                       │ Webhook
                       ▼
       受信Lambda(関数URL): 署名検証・本人確認・重複排除 → DynamoDBに一時保存
                       │ 非同期起動
                       ▼
       処理Lambda(ロックで1つずつ): 10秒待ってまとめて処理
         ├─ Claude: 連絡を構造化
         ├─ DynamoDB: 既存イベントと照合・保存
         ├─ Googleカレンダー: 予定と【要返信】予定を作成・更新
         └─ LINEに結果を返信
```

設計書: [`docs/superpowers/specs/2026-11-30-line-shobodan-bot-design.md`](../docs/superpowers/specs/2026-11-30-line-shobodan-bot-design.md)

## 費用の目安

| 項目 | 目安 |
|---|---|
| AWS Lambda / DynamoDB / SSMパラメータストア(標準) | 無料枠内(0円) |
| LINE Messaging API | 返信は無料。pushは失敗時の通知だけ(無料枠 月200通) |
| Google Calendar API | 無料 |
| Claude API(`claude-haiku-5-5`) | 最初に$5の前払いが必要。1通あたり約0.2円なので、$5で3,000通以上読めます(クレジットの有効期限は1年) |

読み取りの精度が足りないときは、デプロイ時の `ClaudeModel` を `claude-sonnet-5-5`(約2〜3円/通)や `claude-opus-5-5`(約5円/通)に変えられます。

---

## 初期設定

必要なもの: AWSアカウント、LINEアカウント、Googleアカウント、Anthropic APIキー、Mac に [AWS CLI](https://docs.aws.amazon.com/ja_jp/cli/latest/userguide/getting-started-install.html) と [AWS SAM CLI](https://docs.aws.amazon.com/ja_jp/serverless-application-model/latest/developerguide/install-sam-cli.html)。

### 1. LINE公式アカウントとMessaging APIチャネルを作る
Messaging APIのチャネルは、LINE Developers から直接は作れません。先にLINE公式アカウントを作り、そこでMessaging APIを有効にします。
1. [LINE公式アカウントの作成ページ](https://entry.line.biz/start/jp/) で「未認証アカウントを開設する」を選び、LINEアカウントでログインします。
   アカウント名(例「消防団カレンダー」)、メールアドレス、業種などを入れて作成します。料金プランは無料の「コミュニケーションプラン」で十分です。
2. [LINE Official Account Manager](https://manager.line.biz/) で作ったアカウントを開き、「設定」→「Messaging API」→「Messaging APIを利用する」を押します。
   プロバイダー(名前は何でも可、例「自分用」)を作成・選択して有効にします。
3. 同じManagerの「設定」→「応答設定」で次のように設定します。
   - 応答メッセージ:オフ
   - あいさつメッセージ:オフ
   - Webhook:オン
4. [LINE Developers](https://developers.line.biz/console/) にログインし、プロバイダー →(作成されたチャネル)を開いて次の3つを控えます。
   - 「チャネル基本設定」の **チャネルシークレット**
   - 「チャネル基本設定」の **あなたのユーザーID**(`U` で始まる文字列。これが本人のuserIdです)
   - 「Messaging API設定」の **チャネルアクセストークン(長期)**(「発行」を押して表示します)
5. 「Messaging API設定」のQRコードを読み取って、Botを友だち追加します。

### 2. Googleのサービスアカウントを作り、カレンダーを共有する
Botは「サービスアカウント」(Bot専用のGoogleアカウント)でカレンダーに書き込みます。
ブラウザでのログインやトークンの期限切れはなく、Botが触れるのは共有したカレンダーだけです。

1. [Google Cloud Console](https://console.cloud.google.com/) でプロジェクトを選びます(既存の「My First Project」などで可)。
2. 「APIとサービス」→「ライブラリ」で **Google Calendar API** を検索し、「有効にする」を押します(有効なら不要)。
3. 「IAMと管理」→「サービスアカウント」→「サービスアカウントを作成」を押します。
   - 名前は例「shobodan-bot」にします。
   - 「権限」と「アクセス権」の画面は何も設定せず、「完了」を押します。
4. 作ったサービスアカウントを開き、「キー」タブ →「キーを追加」→「新しい鍵を作成」→「JSON」を選びます。JSONファイルがダウンロードされます。
   **このファイルはパスワードと同じです。** 人に送ったり、リポジトリに入れたりしないでください。
5. サービスアカウントのメールアドレス(`shobodan-bot@プロジェクトID.iam.gserviceaccount.com` のような形)をコピーします。
6. [Googleカレンダー](https://calendar.google.com/) の設定 → 左の「マイカレンダーの設定」で登録先のカレンダーを選びます →「特定のユーザーまたはグループと共有する」→「ユーザーやグループを追加」の順に進みます。
   - 5のメールアドレスを入れます。
   - 権限は **「予定の変更」** にします。
7. 同じ画面の下の「カレンダーの統合」にある **カレンダーID** を控えます(メインのカレンダーならGmailアドレスです)。

### 3. Anthropic APIキーを作る
[Claude Console](https://platform.claude.com/) でAPIキーを作成し、少額のクレジットを入れておきます。

### 4. AWSに秘密情報を登録する(SSMパラメータストア)
リージョンは、AWSアカウント(プロジェクト)に設定されているものを使います。以下の例は `ap-southeast-2`(シドニー)です。東京など別のリージョンなら読み替えてください。値はシェルの履歴に残らないよう、`read -s` で入力します(Mac標準のzshの書き方です)。
```bash
export AWS_REGION=ap-southeast-2
for name in line/channel_secret line/access_token anthropic/api_key; do
  read -rs "v?$name: "; echo
  aws ssm put-parameter --name "/shobodan-bot/$name" --type SecureString --value "$v" --overwrite
done
```
サービスアカウントの鍵は、ダウンロードしたJSONファイルをそのまま登録します(パスは自分のファイルに読み替えてください)。
```bash
aws ssm put-parameter --name /shobodan-bot/google/service_account_json --type SecureString --value file://$HOME/Downloads/鍵ファイル名.json --overwrite
```
登録できたら、ダウンロードしたJSONファイルは削除して構いません。

### 5. デプロイする
```bash
cd line_bot
sam build
sam deploy --guided
```
`--guided` で聞かれる項目:
- Stack Name: `shobodan-bot`
- AWS Region: アカウントのリージョン(例 `ap-southeast-2`)
- `OwnerLineUserId`: 手順1-4の「あなたのユーザーID」
- `LineGroupName`: 消防団のLINEグループ名(例 `○○分団`)
- `CalendarId`: 手順2-7のカレンダーID(メインのカレンダーならGmailアドレス)
- `ClaudeModel`: `claude-haiku-5-5` のまま
- 「ReceiverFunction has no authentication. Is this okay?」には `y` で答えます。LINEの署名で検証しているので問題ありません。
- それ以外は既定値のままで構いません。2回目以降は `sam build && sam deploy` だけで済みます。

最後に表示される `WebhookUrl` を控えます。

### 6. LINEにWebhook URLを設定する
LINE Developers の「Messaging API設定」で次のように設定します。
1. Webhook URL に `WebhookUrl` を入れて「検証」を押し、「成功」と出ることを確認します。
2. 「Webhookの利用」をオンにします。

### 7. 請求アラートを設定する(おすすめ)
AWSコンソール →「Billing and Cost Management」→「予算(Budgets)」で予算を作ります。
- 種類は「月次コスト予算」、金額は **1 USD(約100円)** にします。
- 超えたらメールが来るように設定します。

### 8. 試す
1. 消防団グループの連絡を長押しして「転送」を選び、Botに送ります。
2. 10秒ほどでBotから「📅 登録しました: …」と返信が来て、カレンダーに予定が入ります。
3. 余裕があれば、次のことも一度試しておくと安心です。
   - 続報を転送する
   - 投票そのものを転送する(「テキストのみ対応です」と返ってくれば想定どおりです)
   - 連絡を何件かまとめて転送する

---

## グループに直接入れて自動で登録する(転送不要)
Botを消防団のLINEグループに招待すると、グループに投稿された連絡を自動で読み取ります。
Botはグループには何も書き込みません。登録したときだけ、あなた個人に通知します。
**Botは他の団員にも見えて、全員の投稿がAIに送られます。グループの管理者の了解を取ってから使ってください。**

1. [LINE Official Account Manager](https://manager.line.biz/) →「設定」→「アカウント設定」→「機能の利用」で、**「グループトーク・複数人トークへの参加を許可する」** をオンにします。
2. 消防団のグループで「招待」から、Bot(「濃南消防団カレンダー」など)を招待します。
3. Botからあなた個人に「『〇〇』に参加しました…」と届くので、Botとのトークで **「登録」** と送ります。
4. 以後、そのグループの投稿のうち、消防団の連絡だけが自動で登録されます。雑談には反応しません。
   - 止めたいときは、Botとのトークで「解除」と送ります。Botをグループから退出させても構いません。
   - 登録していないグループにBotが招待されても、そこの投稿は無視します。
   - 転送での登録も、今までどおり使えます。

グループの投稿ごとにAIが内容を確認するので、Claudeの費用は投稿数に比例して増えます(Haikuで1投稿あたり約0.2円)。
登録の通知は、LINEの無料枠(月200通)のpushメッセージを使います。

## 使い方のコツ
- **投票は転送できません。** 投票の告知文(「出欠を25日までに投票してください」など)を転送すると、締切を読み取ります。
- 何件かまとめて転送しても、10秒以内に届いた分は1件の連絡として読み取ります。
- 読み間違いがあったら、カレンダー上で直してください。ただし説明欄は次の続報で作り直されます。直したい内容を書いた訂正のメッセージをBotに送るのが確実です。
- カレンダーで予定を消すと、そのイベントは以後更新されません。

## サービスアカウント鍵の再登録
Botから「⚠️ Googleの認証に失敗しました」と届いたら、鍵が削除または無効化されています。
1. 手順2-4と同じ手順で新しいJSON鍵を作ります。
2. 手順4の `put-parameter` コマンドで登録し直します。
3. 失敗した連絡をもう一度Botに転送します。デプロイし直す必要はありません。

「⚠️ Googleカレンダーにアクセスできません」と届いたら、次の2点を確認してください。
- 手順2-6のカレンダー共有が「予定の変更」になっているか
- デプロイ時の `CalendarId` が正しいか

## 開発
```bash
cd line_bot
uv sync
uv run pytest
```
実際のClaude APIでの読み取りを確認するには、`samples/` のサンプル連絡文を使います(APIキーが必要です)。
```bash
read -rs "ANTHROPIC_API_KEY?APIキー: "; export ANTHROPIC_API_KEY; echo
uv run python scripts/try_extract.py samples/*.txt
```
