# Digital Technology Portfolio

**「できたらいいな」を、技術で形にする。**

薬学を専攻する中で、研究や日常生活で感じた課題を、プログラミングや外部サービスの連携によって解決する仕組みづくりに取り組んできました。

[作品紹介ページ（HTML）](index.html) ※ GitHub Pagesを設定した場合はWebサイトとして閲覧できます。

## 01 | qPCR自動解析・レポート生成
**Python / R / pandas / 統計解析 / 可視化**

実験のたびに行うデータの統合・補正・集計・作図・資料作成を一連の処理にしました。Rでの解析から始め、複数の内部標準への対応やレポート生成へと機能を拡張し、Python版では入力形式や品質確認、統計検定などを整理しました。

- 複数のExcelファイルを統合し、サンプル名を分解
- 技術反復の集計、複数内部標準の幾何平均による補正、基準群に対する相対定量
- 品質確認用シート、統計検定、グラフ、Excel・PowerPoint出力
- 計算過程や品質フラグを確認できるようにする設計

![架空データによる出力](qpcr/demo/graph_images/qPCR_All_Primers_Common_Y_Axis.png)

[Pythonコード](qpcr/analyzer.py) ｜ [架空の入力データ](qpcr/sample/synthetic_input.xlsx) ｜ [Excel出力例](qpcr/demo/qPCR_Relative_Standard_Curve_Report.xlsx) ｜ [PowerPoint出力例](qpcr/demo/qPCR_Relative_Standard_Curve_Graphs.pptx)

## 02 | DOI入力による論文登録の自動化
**Python / Crossref API / Notion API**

論文情報を手作業で入力する手間を減らすため、DOIから書誌情報を取得し、Notionのデータベースに登録する処理を構築しました。登録先のプロパティ型に合わせて情報を整形し、取得失敗や欠損にも対応します。

`DOI入力 → Crossrefから情報取得 → 項目の整形 → Notion登録`

[Pythonコード](notion/add_doi_to_notion.py) ｜ [オフラインテスト](notion/demo.py) ｜ [模擬実行結果](notion/demo_result.txt)

## 03 | Web情報の自動監視・通知
**Python / Selenium（元の作品） / 通知API（元の作品）**

宿泊施設の空室を繰り返し手動確認する手間をなくすため、Webページの予約可否を判定し、通知する仕組みに取り組みました。似た色の別の要素を誤検知しないよう、判定対象のボタンや予約不可の表示を特定する工夫をしました。

`ページ情報 → 対象要素の判定 → 空き枠検知 → 通知`

公開デモは架空のHTMLを順番に読み込む簡略版です。実サイトへのアクセス、予約操作、外部通知は行いません。空きが生じたときだけコンソールに通知する例を実装しています。

[公開デモコード](monitor/monitor_demo.py) ｜ [模擬実行結果](monitor/demo_result.txt)

## 公開版について

- 研究上の機密情報や個人設定を含まないよう、公開向けに構成を変更しました。qPCRの遺伝子名、実験条件、数値はすべて架空です。
- 元の開発および公開版の整理には生成AIを活用しています。公開デモは既存作品を基にした再構成です。
- qPCRは架空入力でファイル生成まで確認済み。統計手法の完全な妥当性やR版との一致を保証するものではありません。PowerPointは画像として出力されます。
- Notionは模擬API応答による変換処理を確認済み。実際の外部API接続は未検証です。元のNotion API仕様に基づくコードです。
- ホテル監視はローカルデモのみ検証済みです。

## デモの実行方法（任意）

Python 3.10以上を想定。必要なパッケージをインストールして、リポジトリの最上位から実行します。

```sh
python -m pip install -r requirements.txt
python qpcr/analyzer.py --input-dir qpcr/sample --output-dir qpcr/demo_local
python notion/demo.py
python monitor/monitor_demo.py
```

実サービスへの接続には別途本人の環境設定・権限が必要です。公開用コードに実際の認証情報は含めていません。
