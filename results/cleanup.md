# リソースの削除

2026-12-22 21:49〜21:55 ごろ（日本時間）に実施した。

## 手順

1. 動いている Workflows の実行が 0 件であること、プロジェクト内の Workflows がこの実験の 2 つだけであることを確認した。
2. `terraform destroy` で 17 件を削除した。15 件は消え、API の無効化 2 件は失敗した。
3. 2 つの API は互いに依存していて、1 つずつでは無効にできなかった。次のコマンドでまとめて無効にした。

   ```bash
   gcloud services disable workflows.googleapis.com workflowexecutions.googleapis.com --force
   ```

4. もう一度 `terraform destroy` を実行し、状態ファイルが空になった。

`infra/main.tf` には、2 つをまとめて無効にする設定（`disable_dependent_services`）を足した。足したあとの設定で削除をやり直してはいない。

## 確認の結果

| 対象 | 残り |
| --- | --- |
| Cloud Run の `exp2-*` | 0 |
| Workflows（`exp2-main`、`exp2-hybrid`） | API の無効化の前に `terraform destroy` で削除 |
| Artifact Registry の `exp2-images` | 0 |
| サービスアカウント `exp2-*` | 0 |
| プロジェクトの IAM にある `exp2-` のメンバー | 0 |
| 有効な API | 無効化の前後で減ったのは、上の 2 つだけ |
| ローカルのコンテナイメージ | 0 |

## 残っているもの

- Workflows のサービスエージェントに付いた `roles/workflows.serviceAgent`。監査ログでは、この実験で API を有効にした 20:28 のあと、20:30 に Google のシステム（`service-agent-manager@system.gserviceaccount.com`）が付けていた。この実験で付いたものである。API は無効で、Workflows も残っていないため、使われていない。消すと、あとで API を有効にし直したときに自動で付くかを確認していないので、残した。
- Cloud Logging と Cloud Trace の記録。保存期間が過ぎるまで残る。
