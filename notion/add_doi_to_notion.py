import os
import requests
# bibtexparser は今回は使わないけど、将来的に必要になるかもしれないからコメントアウトしておくね
# import bibtexparser

# =========================
# ここ、めっちゃ大事な設定部分だよ！
# =========================
# Notion API設定
# 認証情報は環境変数に設定し、コードやGitHubには記載しない。
NOTION_TOKEN = os.getenv("NOTION_TOKEN", "")
# データベースIDも環境変数から読み込む。
NOTION_DATABASE_ID = os.getenv("NOTION_DATABASE_ID", "")
NOTION_CLIENT = None

# Notionのプロパティ名とBibTeXデータのキーを紐付け！
# ここでNotionのプロパティ名と、取得した論文情報のどの項目を紐付けるかを設定するよ。
# もしNotionのプロパティ名を変更したら、ここも変える必要があるから気をつけてね！
CONFIG = {
    "propnames": {
        "title": "Title",
        "author": "Authors", # ここ、元々'authors'だったけど、CrossRefのデータに合わせるために'author'に変えたよ！
        "year": "Year",
        "journal": "Journal",
        "type": "Type",
        "howpublished": "HowPublished",
        "pages": "Pages",
        "publisher": "Publisher",
        "edition": "Edition",
        "volume": "Volume",
        "issue": "Issue",
        "citekey": "Citekey",
        "doi": "DOI",
        "subject": "Subject",
        "pdf": "PDF",
        "first": "First",
        "cite in": "Cite in"
    }
}

# =========================
# DOIから論文データを取ってくる関数！
# CrossRef APIを使って、DOIから論文の詳細情報を引っ張ってくるよ。
# =========================
def fetch_bibtex_data(doi):
    url = f"https://api.crossref.org/works/{doi}"
    headers = {
        # ここは、君のメールアドレスとかを書いておくと、API提供者に「誰が使ってるか」が伝わるから親切だよ！
        "User-Agent": "NotionBibtexBot/1.0 (mailto:contact@example.invalid)"
    }
    
    print(f"📡 DOI: {doi} の情報を CrossRef API から取得中...")
    try:
        response = requests.get(url, headers=headers, timeout=20)
        response.raise_for_status() # HTTPエラーがあればここで例外を発生させるよ！

        data = response.json().get("message", {})
        
        # 著者情報の整形（CrossRefの形式に合わせる）
        authors = []
        for author_info in data.get("author", []):
            name_parts = []
            if "given" in author_info:
                name_parts.append(author_info["given"])
            if "family" in author_info:
                name_parts.append(author_info["family"])
            if name_parts: # 名前がちゃんとあれば追加
                authors.append(" ".join(name_parts))

        # 論文情報を辞書形式で返すよ
        bib_data = {
            "title": data.get("title", [None])[0],
            "author": authors, # リストとして渡す
            "journal": data.get("container-title", [None])[0],
            # 発行年を取るロジック、ちょっと複雑だけど、いくつかパターンを試して取得するよ
            "year": data.get("published-print", {}).get("date-parts", [[None]])[0][0]
                    or data.get("published-online", {}).get("date-parts", [[None]])[0][0]
                    or data.get("created", {}).get("date-parts", [[None]])[0][0],
            "doi": data.get("DOI"),
            "publisher": data.get("publisher"),
            "volume": data.get("volume"),
            "pages": data.get("page"),
            "issue": data.get("issue"),
            "ENTRYTYPE": data.get("type", "article-journal"), # 論文のタイプ
            "Citekey": data.get("DOI").split("/")[-1] if data.get("DOI") else None # DOIの最後の部分をCitekeyにする
        }
        
        print("✅ 論文情報を取得しました！")
        # デバッグ用に取得したデータの一部を表示してみるよ
        print(f"   タイトル: {bib_data.get('title')}")
        print(f"   著者: {', '.join(bib_data.get('author', []))}")
        print(f"   年: {bib_data.get('year')}")
        
        return bib_data

    except requests.exceptions.HTTPError as e:
        print(f"❌ CrossRef APIエラー ({e.response.status_code}): {e.response.text}")
        print("   DOIが間違っているか、APIの呼び出しに問題があるかもしれません。")
    except requests.exceptions.ConnectionError as e:
        print(f"❌ ネットワーク接続エラー: {e}")
        print("   インターネット接続を確認してください。")
    except requests.exceptions.Timeout:
        print("❌ リクエストがタイムアウトしました。APIからの応答が遅いようです。")
    except Exception as e:
        print(f"❌ 論文情報取得中に予期せぬエラーが発生しました: {e}")
    return None

# =========================
# Notionデータベースのスキーマ（設計図）を取ってくる関数！
# これがないと、Notionのプロパティのタイプが分からなくて困っちゃうからね。
# =========================
def get_notion_database_schema():
    print("📋 Notionデータベースのスキーマを取得中...")
    try:
        db = NOTION_CLIENT.databases.retrieve(database_id=NOTION_DATABASE_ID)
        print("✅ スキーマを取得しました！")
        return db["properties"]
    except Exception as e:
        print(f"❌ Notionデータベーススキーマ取得エラー: {e}")
        print("   NotionのAPIトークンかデータベースIDが間違っている可能性があります。")
        return None

# =========================
# 取得した論文データをNotionのプロパティ形式に変換する関数！
# Notionのプロパティのタイプに合わせて、データをいい感じに整形するよ。
# =========================
# =========================
# =========================
# 取得した論文データをNotionのプロパティ形式に変換する関数！
# =========================
def build_notion_properties(bib_data):
    properties = {}
    prop_map = CONFIG["propnames"]
    
    print("DEBUG: build_notion_properties関数が開始されました。")
    print(f"DEBUG: bib_dataの内容: {bib_data}") # bib_dataの中身を見る

    notion_schema = get_notion_database_schema()
    if not notion_schema:
        print("⚠️ Notionスキーマが取得できないため、プロパティの構築をスキップします。")
        return None

    # Notionスキーマから'Title'プロパティの情報を取り出してみる (DEBUG用)
    title_prop_name_in_config = CONFIG["propnames"].get("title")
    if title_prop_name_in_config:
        title_prop_schema = notion_schema.get(title_prop_name_in_config)
        if title_prop_schema:
            print(f"DEBUG: Notionスキーマにおける '{title_prop_name_in_config}' (Title) プロパティのタイプ: {title_prop_schema.get('type')}")
        else:
            print(f"DEBUG: Notionスキーマに '{title_prop_name_in_config}' (Title) プロパティが見つかりませんでした。")

    # bib_dataの内容をNotionのプロパティ形式に変換するループ
    for bib_key, bib_value in bib_data.items():
        key_lower = bib_key.lower()
        
        # CONFIGに紐付けられていないキーはスキップ
        if key_lower not in prop_map:
            # print(f"DEBUG: bib_key '{bib_key}' はprop_mapにありません。スキップします。")
            continue

        prop_name = prop_map[key_lower] # Notionでのプロパティ名
        
        # Notionスキーマにプロパティが存在しない場合はスキップ
        if prop_name not in notion_schema:
            print(f"⚠️ Notionデータベースにプロパティ '{prop_name}' が見つかりません。スキップします。")
            continue

        prop_type = notion_schema[prop_name].get("type") # Notionでのプロパティタイプ
        
        # 値がNoneの場合はスキップ (NotionではNoneを直接設定できないプロパティが多い)
        if bib_value is None:
            # print(f"DEBUG: bib_value for '{bib_key}' is None. Skipping.")
            continue

        try:
            if prop_type == "multi_select":
                # AuthorsやSubjectなど、複数選択のプロパティ
                if prop_name == "Authors":
                    # 著者情報（CrossRef対応）
                    if isinstance(bib_value, list):
                        authors = [a.strip() for a in bib_value if a.strip()]
                    elif isinstance(bib_value, str):
                        authors = [a.strip() for a in bib_value.replace("\n", "").split(" and ") if a.strip()]
                    else:
                        authors = []
                    properties[prop_name] = {"multi_select": [{"name": a} for a in authors]}
                else:
                    # 他の multi_select（例：Subject など）
                    if isinstance(bib_value, str):
                        values = [v.strip() for v in bib_value.split(",") if v.strip()]
                    elif isinstance(bib_value, list):
                        values = [v.strip() for v in bib_value if v.strip()]
                    else:
                        values = []
                    properties[prop_name] = {"multi_select": [{"name": v} for v in values]}

            elif prop_type == "title":
                print(f"DEBUG: 'Title' プロパティを処理中。")
                print(f"DEBUG: bib_key: {bib_key}, bib_value: {bib_value}")
                print(f"DEBUG: bib_valueの型: {type(bib_value)}")
                if bib_value:
                    properties[prop_name] = {"title": [{"text": {"content": str(bib_value)}}]}
                    print(f"DEBUG: properties['{prop_name}'] の構築結果: {properties[prop_name]}")
                else:
                    print(f"DEBUG: 'Title' の bib_value が空またはNoneです。プロパティを構築できませんでした。")
                    properties[prop_name] = {"title": [{"text": {"content": "No Title Provided"}}]}
                    print(f"DEBUG: タイトルが空のため、ダミータイトルを設定しました。")

            elif prop_type == "rich_text":
                properties[prop_name] = {"rich_text": [{"text": {"content": str(bib_value)}}]}

            elif prop_type == "number":
                try:
                    # Not empty check is important for number property
                    if bib_value is not None and str(bib_value).strip() != '':
                        properties[prop_name] = {"number": int(bib_value)}
                except ValueError: # 数値変換エラーをキャッチ
                    print(f"⚠️ '{prop_name}' の値 '{bib_value}' を数値に変換できませんでした。スキップします。")
                    continue # 数値変換に失敗した場合はスキップ

            elif prop_type == "select":
                if bib_value: # 値が空でなければ設定
                    properties[prop_name] = {"select": {"name": str(bib_value)}}

            elif prop_type == "url":
                if bib_value: # 値が空でなければ設定
                    properties[prop_name] = {"url": str(bib_value)}
            
            # PDFファイルプロパティの処理（'files'タイプ）
            # これは bib_data に 'pdf' があれば処理されるが、Notion APIで「files」プロパティにURLを設定する場合は「external」を使う
            elif prop_type == "files" and prop_name == "PDF":
                if bib_value:
                    properties[prop_name] = {
                        "files": [{"name": "PDF", "external": {"url": str(bib_value)}}]
                    }
                else:
                    properties[prop_name] = {"files": []}


            # 他のプロパティタイプ (date, checkbox など) は必要に応じて追加
            # elif prop_type == "date":
            #     properties[prop_name] = {"date": {"start": str(bib_value)}}
            # elif prop_type == "checkbox":
            #     properties[prop_name] = {"checkbox": bool(bib_value)}


        except Exception as e:
            print(f"❌ Notionプロパティ '{prop_name}' の構築中にエラーが発生しました: {e}")
            print(f"    データ: キー='{bib_key}', 値='{bib_value}', Notionタイプ='{prop_type}'")
            continue
            
    # PDFファイルのURLを追加 (もし bib_data に 'pdf' キーがある場合)
    # 上のforループ内で prop_type == "files" で処理されない場合に備えてここにも残しておく
    # ただし、基本的にはprop_typeでの処理が優先されるべき
    # Notionで'PDF'プロパティを 'files' タイプに設定している前提
    if "pdf" in bib_data and bib_data["pdf"]:
        # Notionのスキーマに 'PDF' プロパティがあり、かつタイプが 'files' の場合のみ処理
        if "PDF" in notion_schema and notion_schema["PDF"]["type"] == "files":
            # 既にpropertiesに'PDF'が追加されていなければ追加（重複回避）
            if "PDF" not in properties:
                properties["PDF"] = {
                    "files": [{"name": "PDF", "external": {"url": bib_data["pdf"]}}]
                }
        else:
            print("⚠️ Notionに 'PDF' というファイルタイプのプロパティが見つからないか、タイプが間違っています。")
            print("   PDFファイルを登録したい場合は、Notionデータベースに'PDF'という名前で'ファイル&メディア'タイプのプロパティを作成してください。")


    # 初期化したいプロパティがあれば、ここで追加するよ (Notionに空のプロパティとして作成される)
    # ただし、これらは上記のforループでデータが設定されなかった場合のみ適用される
    if "Cite in" in notion_schema and notion_schema["Cite in"].get("type") == "multi_select":
        properties.setdefault("Cite in", {"multi_select": []})
    if "Subject" in notion_schema and notion_schema["Subject"].get("type") == "multi_select":
        properties.setdefault("Subject", {"multi_select": []})
    if "First" in notion_schema and notion_schema["First"].get("type") == "select":
        properties.setdefault("First", {"select": {"name": "No"}})


    print(f"DEBUG: build_notion_properties関数が終了します。最終properties: {properties}")
    return properties
# =========================
# Notionにデータを登録する関数！
# =========================
def add_to_notion(properties):
    # タイトルが設定されていないとNotionに登録できないから、ここで最終チェック！
    title_prop_name = CONFIG["propnames"]["title"]
    if title_prop_name not in properties or not properties[title_prop_name]["title"]:
        print("❌ エラー: Notionに登録するためのタイトルが見つかりません。")
        return

    try:
        # 登録する論文のタイトルをここで取得しておく
        title_text = properties[title_prop_name]["title"][0]["text"]["content"]
        
        print(f"🚀 '{title_text}' の情報をNotionに登録中...")
        response = NOTION_CLIENT.pages.create(
            parent={"database_id": NOTION_DATABASE_ID},
            properties=properties
        )
        print(f"✅ 成功！ '{title_text}' の情報がNotionに登録されました！")
        # 登録されたページのURLとかも表示すると便利かもね
        # print(f"   NotionページURL: {response['url']}")

    except Exception as e:
        print(f"❌ Notion登録エラー: {e}")
        # もしNotion APIのエラーレスポンスがあれば、詳細を出力してみる
        if hasattr(e, 'body'):
            print(f"   Notion APIからの詳細エラー: {e.body}")
        print("   Notionのプロパティ設定や権限を確認してみてください。")

# =========================
# メインの処理！プログラムを動かすとここから始まるよ！
# =========================
def main():
    global NOTION_CLIENT
    if not NOTION_TOKEN or not NOTION_DATABASE_ID:
        raise SystemExit("Set NOTION_TOKEN and NOTION_DATABASE_ID in your environment first.")
    from notion_client import Client
    NOTION_CLIENT = Client(auth=NOTION_TOKEN, notion_version="2022-06-28")
    while True: # DOIを連続で入力できるようにループするよ
        doi = input("\nDOIを入力してください（終了する場合は 'q' を入力）: ").strip()
        
        if doi.lower() == 'q':
            print("プログラムを終了します。またね！")
            break

        if not doi:
            print("❌ DOIが入力されていません。もう一度入力してください。")
            continue

        # まず論文情報を取ってくる
        bib_data = fetch_bibtex_data(doi)

        if bib_data:
            # 取得したデータをNotionのプロパティ形式に変換
            notion_properties = build_notion_properties(bib_data)
            
            if notion_properties: # 変換に成功したらNotionに登録！
                add_to_notion(notion_properties)
            else:
                print("❌ Notionプロパティの構築に失敗しました。Notionへの登録をスキップします。")
        else:
            print("❌ 論文情報の取得に失敗したため、Notionへの登録はできませんでした。")

# このファイルが直接実行されたら、main関数を呼び出すよ！
if __name__ == "__main__":
    main()