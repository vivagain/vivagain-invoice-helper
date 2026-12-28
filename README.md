# invoice-helper

領収書をスキャンしたPDF(複数可)から、次の3つを同じNo.で作るスキルです。Claude Code、Codex、agy(Antigravity)で使えます。

1. 経費精算の申請用Excel
2. MoneyForward登録用の仕訳帳CSV
3. 領収書ごとに分割したPDF(`No1_20261103_会議費_見本食堂中央店_5000円.pdf`)

必要なものはPython 3.11以上だけです。仕様は [docs/requirements.md](docs/requirements.md) にあります。

## インストール

### Claude Code

```bash
claude plugin marketplace add vivagain/vivagain-invoice-helper
claude plugin install vivagain@vivagain
```

### Codex

```bash
codex plugin marketplace add vivagain/vivagain-invoice-helper
codex plugin add vivagain@vivagain
```

### agy(Antigravity)

URLは `plugins/vivagain` まで指定してください。

```bash
agy plugin install https://github.com/vivagain/vivagain-invoice-helper/tree/main/plugins/vivagain
```

インストールしたら、エージェントを起動し直してください。

## 使い方

| エージェント | 呼び出し方 |
|---|---|
| Claude Code | `/vivagain:invoice-helper` |
| Codex | `$vivagain:invoice-helper` |
| agy | 「invoice-helperで、領収書を整理して」と頼む |

続けて、PDFかフォルダの場所を伝えます。例: `/vivagain:invoice-helper receipts/`。Claude CodeとCodexでも、「`receipts/` の領収書を整理して」のように頼むだけで使えます。

読み取りのあと、飲食の人数、顧客対応の有無、読みにくい箇所を聞かれます。答えると `output/<日時>/result/` に出力されます。

出力後に、人が行うこと:

- Excelの社名 `●●株式会社`(上部の図形)と氏名 `●●●` を記入する
- CSVの `●●の経費` を置き換える
- 定期代など領収書がないものを、ExcelとCSVの両方に追記する(No.は最後の番号の続き)

## 情報の扱い

領収書の画像は、使っているエージェントのAIサービスに送られます。スクリプト自体は通信しません。`output/` と `docs/samples/` はGitの対象外です。

## 開発

```bash
python3 -m unittest discover -s tests
```

スキルの本体は `plugins/vivagain/skills/invoice-helper/` の1か所です。版を上げるときは、`.claude-plugin`、`.codex-plugin`、`.antigravity-plugin` の3つの `plugin.json` をそろえてください。

PDFの処理には、同梱の [pypdf](https://github.com/py-pdf/pypdf) 7.4.2(BSD-3-Clause)を使っています。
