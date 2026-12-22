# adk-orchestration-workflow-vs-llm

複数の AI エージェントを呼ぶ手順を、Cloud Workflows に書く場合と、進行役の LLM に任せる場合で比べた検証のコードと記録。題材は架空の通販の問い合わせ対応で、会社名、注文、規約はすべて架空のもの。結果は [REPORT.md](REPORT.md) にある。

検証は 2 回に分かれる。

- **Agent Runtime 版**: 5 つの役割を別々のエージェントとして Agent Runtime に置き、権限も役割ごとに分けた。REPORT.md の「Agent Runtime 版」の章
- **Cloud Run 版**: 先に行った検証。すべての役割を 1 つの Cloud Run に置いた。調べる対象だけを LLM に決めさせる方式も測った

記録では方式を記号で表す。

| 記号 | 方式 |
| --- | --- |
| W | Cloud Workflows の YAML に手順を書く |
| L | 進行役の LLM に手順を文章で伝える |
| H | 調べる対象の一覧だけを LLM に出させ、残りを Workflows に置く（Cloud Run 版だけ） |

| 場所 | Agent Runtime 版 | Cloud Run 版 |
| --- | --- | --- |
| 設計 | `docs/design-agent-runtime.md` | `docs/design.md` |
| エージェント | `role_agents/` | `app/` |
| Workflows の YAML | `workflow-agent-runtime/` | `workflow/` |
| Terraform | `infra-agent-runtime/` | `infra/` |
| 記録 | `results-agent-runtime/` | `results/` |

測定と集計のスクリプトは `measure/`、テストは `tests/` にある。

```bash
uv sync
uv run pytest -q                                                              # テスト（クラウド不要）
uv run python -m measure.analyze results-agent-runtime/main.jsonl             # 記録の集計（クラウド不要）
uv run python -m measure.handover_agents results-agent-runtime/main.jsonl     # 役割の間で渡したデータの比較（クラウド不要）
```

測定のやり直しには Google Cloud のプロジェクトが必要で、費用がかかる。検証に使ったクラウドの資源は削除済み。
