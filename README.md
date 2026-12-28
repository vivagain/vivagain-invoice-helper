# invoice-helper

領収書をスキャンしたPDF(複数可)から、次の3つを同じNo.で作るスキルです。Claude Code、Codex、agy(Antigravity)で使えます。

1. 経費精算の申請用Excel
2. MoneyForward登録用の仕訳帳CSV
3. 領収書ごとに分割したPDF(`No1_20261103_会議費_見本食堂中央店_5000円.pdf`)

必要なものはPython 3.11以上だけです。仕様は [docs/requirements.md](docs/requirements.md) にあります。

## インストール

`<場所>` は、このリポジトリのフォルダの絶対パスです。GitHubに置いた場合は、Claude CodeとCodexでは `owner/repo`、agyでは `https://github.com/<owner>/<repo>/tree/main/plugins/invoice-helper` も使えます。

```bash
# Claude Code
claude plugin marketplace add <場所>
claude plugin install invoice-helper@invoice-helper

# Codex
codex plugin marketplace add <場所>
codex plugin add invoice-helper@invoice-helper

# agy(plugins/invoice-helper まで指定する)
agy plugin install <場所>/plugins/invoice-helper
```

## 使い方

エージェントを起動し、「`receipts/` の領収書を整理して」のように頼みます。直接呼ぶときは、Claude Codeでは `/invoice-helper:invoice-helper`、Codexでは `$invoice-helper:invoice-helper` です。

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

スキルの本体は `plugins/invoice-helper/skills/invoice-helper/` の1か所です。版を上げるときは、`.claude-plugin`、`.codex-plugin`、`.antigravity-plugin` の3つの `plugin.json` をそろえてください。

PDFの処理には、同梱の [pypdf](https://github.com/py-pdf/pypdf) 7.4.2(BSD-3-Clause)を使っています。
