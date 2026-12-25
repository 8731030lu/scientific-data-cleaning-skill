# scientific-data-cleaning — Research Data Cleaning Skill (v3.1.0)

Submission for the Agentic Science Playground challenge `challenge-a0e888fa` (research data cleaning).
Public repository: https://github.com/8731030lu/scientific-data-cleaning-skill

## What it does

A loadable Skill (`SKILL.md` + text resources) for cleaning published aggregate-table transcriptions with explicitly injected storage/encoding faults, a data dictionary, per-metric unit/QC rules and a cleaning workorder. It never imputes missing/invalid source values and never infers population statistics; every change is logged and reconcilable.

Core capabilities:
- **Cell-level encoding repair**: cp1252/latin-1 → UTF-8 (priority) or GB18030, iterated for double encoding; zero-width/NBSP/whitespace cleanup; raw value kept in `<field>__raw`; legitimate Latin text is not altered.
- **Unit alias normalization & reversible conversion**: `mg l-1`, `mg·L⁻¹`, `ug/mL`, `℃`, `uM` → canonical units; Decimal arithmetic; `roundtrip_ok`; `<field>__<unit>` output column; dimensional factors for mass/molar concentration, mass, volume, length and mass fraction (cross-dimension conversion refused).
- **Missing-value typing without imputation**, LOD/ND semantics, true zero preserved.
- **Near-key deduplication** (strip/casefold/fullwidth/unit spellings) with `conflicts.csv` and `dropped.csv`.
- **Outlier diagnosis** (`bounds` + Tukey IQR + MAD modified z) with explicit `flag`/`drop`/`winsorize` decisions; drop/winsorize require workorder authorization, otherwise downgraded to `flag`.
- **Cross-table primary-key alignment**: `cross_table_report.json`, `cross_table_conflicts.csv`, `merged_master.csv`; per-table field overrides (`table_fields`) and canonical-unit harmonization.
- **One-command `--auto` mode**: scans `case.json` / dictionary / workorder / tables (CSV, TSV, XLSX incl. multi-sheet workbooks, SQLite), infers config, runs, fills `output_contract` fields (`present` / `auto_filled` / `unresolved`, never fabricating), writes `output_contract_check.json`.
- **Workorder output compliance**: parses explicit deliverable filenames and column lists from task/workorder text, produces requested alias files (column views when all requested columns match normalized names, full-table fallback otherwise) and records `workorder_spec.json` (`requested / satisfied / already_present / unresolved`); core artifacts are never overwritten and unresolved mappings are never fabricated.
- **Stdlib-only fallback** (`scripts/minimal_run.py`) for CSV/TSV/SQLite when pandas is unavailable; also applies workorder output aliases.
- **Report–table reconciliation** by recomputation (`report_reconciliation.json`, `--strict` exit code 4 on mismatch), deterministic reruns, SHA-256 evidence manifest, 40 unittest tests and a synthetic baseline-vs-Skill benchmark.

## Quick start

```bash
python scripts/run_cleaning.py --auto /input --workdir /app/work/run --out /app/output --strict
python scripts/run_cleaning.py examples/config_example.py --workdir examples/work --strict
python scripts/verify_evidence.py examples/work/out
python -m unittest discover -s tests
python benchmark/run_benchmark.py
```

Dependencies: syntax-compatible with Python 3.10+; the full pinned dependency stack (pandas 3.1.2/numpy 2.5.3/matplotlib 3.11.2) requires Python 3.12+ (openpyxl for XLSX; matplotlib optional for charts, skipped and logged if missing). Without pandas, `--auto` falls back to the stdlib pipeline.

## Repository layout

- `SKILL.md` — the Skill protocol (loaded by the evaluator at `/skills/weekly-skill`).
- `scripts/` — `run_cleaning.py`, `units.py`, `workorder_spec.py`, `suggest_config.py`, `minimal_run.py`, `verify_evidence.py`.
- `reference/` — missing codes, unit conversions & aliases, outlier rules, date rules, encoding repair rules, chart/stat rules.
- `templates/` — quality report, result.json, uncertainty register, data dictionary template.
- `examples/` — synthetic dirty data, dictionary, config, invocation guide, sample output.
- `tests/`, `benchmark/` — regression tests, golden hashes, synthetic comparison benchmark.
- `ci/github-actions-tests.yml` — GitHub Actions workflow template (copy to `.github/workflows/` to enable; kept outside `.github` because the available push token lacks the `workflow` scope).

## Notes

- The synthetic benchmark and example outputs are **not** official case answers or platform scores.
- Platform score history: v1 70.6667/100 (attempt 163969); v2 74/100 (attempt 166200); v3.0.1 74/100 (attempt 172241); v3.1.0 local hardening not submitted (no case-level feedback was available).
