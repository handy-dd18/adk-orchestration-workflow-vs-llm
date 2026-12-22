# リソースの削除

2026-12-23 7:50〜8:00 ごろ（日本時間）に実施した。`exp2ar-` の資源はすべて削除した。API 2 つの無効化はできておらず、有効なまま残っている。

## 手順

1. 測定の記録（計画の 245 件と試行 3 件）が push 済みであること、計測の処理と実行中の Workflows がないことを確認した。
2. Agent Runtime の一覧を取り、`exp2ar-` で始まるものが 6 つであることを確かめてから、役割を指定して 1 つずつ削除した。
3. `terraform plan -destroy` を出し、対象の 56 件がすべて今回の資源であることを確かめた。その計画をそのまま実行し、56 件とも削除された。このうち API の 2 件は、Terraform の管理から外しただけで、無効化はしていない。バケットは中身ごと消した。
4. Workflows を使える 43 リージョンのすべてで、Workflows が 0 件であることを確認した。
5. API 2 つを無効にしようとしたが、失敗した。

   ```bash
   gcloud services disable workflows.googleapis.com workflowexecutions.googleapis.com
   gcloud services disable workflowexecutions.googleapis.com
   ```

   `workflows` と `workflowexecutions` は互いに依存していて、どちらを先にしても「もう一方が依存している」という理由で断られた。2 つを並べて指定しても、1 つずつ処理されるので同じ結果になる。Cloud Run 版で使った `--force`（依存する API も無効にする指定）は、今回の承認の範囲にないので使わなかった。

## 確認の結果

一覧の取得はどれも成功した。

| 対象 | 残り |
| --- | --- |
| Agent Runtime（`us-central1`） | 0 |
| Workflows（43 リージョン） | 0 |
| サービスアカウント `exp2ar-*` | 0 |
| バケット `exp2ar-*` | 0 |
| プロジェクトの IAM にある `exp2ar` の付与 | 0。IAM の付与は、作業前の記録と一致した |
| Terraform の状態 | 空 |
| 有効な API | 67。作業前の 65 に `workflows` と `workflowexecutions` が加わったまま |
| `exp2ar-` 以外のサービスアカウントとバケット | 削除の前後で変わっていない |

## 残っているもの

- API の `workflows.googleapis.com` と `workflowexecutions.googleapis.com`。有効なままだが、Workflows は 1 つもない。
- カスタムロール `exp2ar_agent_invoker` と `exp2ar_model_caller`。削除済みの状態で、しばらく一覧に残る。
- Cloud Logging と Cloud Trace の記録。保存期間が過ぎるまで残る。
