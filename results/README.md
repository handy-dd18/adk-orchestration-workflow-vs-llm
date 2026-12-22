# 生データ

1 行が 1 件の JSON。`calls` は `steps` サービスが記録した呼び出しで、W と L で同じ場所で取っている。
問い合わせ、注文、規約はすべて架空。

| ファイル | 内容 |
| --- | --- |
| `branch_stub_W.jsonl`、`branch_stub_H.jsonl` | 固定応答のモデルで Workflows の分岐と障害を確認。H は、全件をトレースする設定で遅くなっている |
| `branch_stub_H_default_tracing.jsonl` | トレースの設定を戻して、H の分岐を 2 回ずつ確認 |
| `pilot_*.jsonl` | 試行（各 24 件）。モック API の応答時間を足す前 |
| `busy/` | 429 が出た回。比較には使わない |
| `main_*.jsonl` | 本測定（W、L、L-min、L-t0、H） |
| `control_W.jsonl` | H と同じ時間帯に流した W（24 件） |
| `cleanup.md` | リソースの削除の記録 |
| `faults_*.jsonl` | 障害の注入。`faults_F6_after_change3_L.jsonl` は変更3 のあとの追加分 |
| `change1_*`、`change2_*`、`change3_*` | 変更後の回帰テスト |
| `approval_restart_W.txt` | 承認待ちのまま再デプロイしたあとの応答（W） |
| `observability/` | 実行履歴とトレースの抜粋 |

事実の判定規則（`measure/inputs.json` の `must` と `must_not`）は、本測定のあとに一度直した。
「承りかねます」「ご希望に添いかねます」のような断り方と、「発送後の変更はできません」という正しい補足を、
誤りと判定していたため。直す前の判定で落ちていたのは W の 4 件（S2、S3 が 2 件、R2）で、
原文を読むとどれも正しい回答だった。直した規則は、すべての方式の全件に適用し直した。
