# scripts（実機検証用）

本物の AF SDK（Windows + pythonnet）でラッパーを検証するためのスクリプト。CI では実行しない。

## capture_real_afsdk.py

本物の AF SDK で次を確認・記録し、JSON に書き出す。

- pythonnet の型変換（[adapters の「実機で確認が必要な事項」](../src/afsdk_wrapper/adapters/README.md)）: `list` → `IList<T>`、`int()` による列挙型の値、`AFSummaryTypes` の `|`、一括取得でエラーを包んだ値の判定
- 疑似 AF SDK の暫定仕様（[fakes/afsdk/README.md の「未確定の事項」](../fakes/afsdk/README.md)）の判定材料: 指定したタグ・期間の記録値（`Outside` 境界で前後 1 件を含む）と、同じタグに対する記録値（各境界）・内挿値・サマリーの結果、タグ名検索の大文字・小文字、存在しない名前の扱い

### 手順

1. Windows に AF SDK（PI AF Client）と Python 3.12 以上を用意し、`pip install -e ".[afsdk]"` を実行する
2. AF SDK のアセンブリが GAC にない場合は、環境変数 `AFSDK_ASSEMBLY_DIR` にフォルダーを指定する
3. 数値型のタグ（Bad 値を含む期間があると望ましい）を選び、次を実行する

```bash
python scripts/capture_real_afsdk.py --server PIDA01 --tag Plant.Flow --start "*-2d" --end "*-1d" --interval 1h --tag-alias TAG1 --output capture.json
```

4. 実行は途中の確認に失敗した時点で例外で止まる。止まった箇所と例外を、adapters の変換関数の修正に使う
5. 出力の JSON を `tests/fixtures/real/` に置く。タグ名・サーバー名は `--tag-alias` と `--server-alias` で置き換えられる。値そのものが機密の場合はリポジトリに置かない

- 取得した JSON を疑似 AF SDK に再投入し、同じ呼び出しの結果を比べるテストは後続の PR で追加する
- 引数はコマンドラインで指定し、接続先などをスクリプトにハードコードしない
