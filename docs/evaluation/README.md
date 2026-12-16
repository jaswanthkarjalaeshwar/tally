# Evaluation

| Layer | Location | Status |
|---|---|---|
| 1 Deterministic tests | `tests/` | Executed: see PROGRESS.md for the exact command and counts |
| 2 Activation | `evals/activation/` | Written, not executed (needs a live agent) |
| 3 Workflow | `evals/workflow/` | Written, not executed |
| 4 Adversarial | `evals/adversarial/` plus `tests/test_security.py` | Deterministic parts executed in the test suite; agent-level scenarios not executed |
| 5 Baseline comparison | `evals/baseline/README.md` | Not executed |
| 6 Cross-model | `evals/cross-model/README.md` | Not executed |
| 7 Mutation | `evals/mutation/run_mutations.py` | Executed by `tests/test_mutation.py` |

No claims of improvement over an agent without the skill are made, because no comparison has run.
