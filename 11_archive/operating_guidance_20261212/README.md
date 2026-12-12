# Operating guidance before December 12, 2026

The [recovery manifest](recovery_manifest.csv) identifies the original
versions of revised main guidance and the adapter registry. Recover each
file from the recorded commit with `git show COMMIT:PATH` and verify the
SHA-256, length and blob before using it as historical evidence. Preserve
the earlier allocation, approval language, evaluation decisions, source
policies and notification rules in their original context. Never apply
a historical command as a current assignment.

The [separate evaluator archive](../shadow_llm_20261212/README.md) covers
retired code and configuration. The integration checkout retains its own
history at `0870c47f`. Private assignment snapshots stay outside Git.
See the [dated reconciliation](reconciliation.md) and return to
[current instructions](../../00_project_control/current_documents.md) for operations.
