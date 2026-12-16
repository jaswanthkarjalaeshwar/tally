# Contributing

Contributions are accepted under the MIT license that covers this project (see `LICENSE`).

- Python 3.10 or newer, standard library only in `skills/token-lens/`. Tests use `unittest`.
- Run before sending a change:
  - `python -m unittest discover -s tests -t . -v`
  - `python tools/validate_skill.py`
  - `python tools/security_lint.py`
  - `python tools/check_stdlib_only.py`
  - `python tools/scan_secrets.py`
- Fixtures are synthetic. Never commit real session logs, credentials or proprietary code. Build
  secret-like strings at runtime in tests. Regenerate fixtures with `python tools/make_fixtures.py`
  and write expected values by hand in tests.
- New provider fields: verify against the provider's source or documentation, record the fact in
  `skills/token-lens/references/adapters.md` with a VERIFIED or UNVERIFIED label, and add a
  fixture.
- Price table updates: edit `skills/token-lens/assets/pricing/*.json`, update `retrieved_at` and
  `sources`, run `python skills/token-lens/scripts/token_lens.py pricing validate <file>`.
- Keep `SKILL.md` under 200 lines; put detail in `references/`.
