# Contributing

## Set up

You need [uv](https://docs.astral.sh/uv/) and git. No AWS account: every test runs offline.

```bash
git clone https://github.com/phungmanhcuong/mockkit-by-example && cd mockkit-by-example
uv sync
```

## Check your change

```bash
uv run pytest --cov                    # fails under 95 % coverage
uv run ruff check . && uv run mypy
```

If you changed `terraform/`, also run the Terraform line in the [README](README.md#run-the-checks).

## Rules

- **A test shows one thing about mockkit or one risk of the service.** Say which in its name.
- **Test the outcome, not the calls**: what is stored, sent or shipped.
- **A new AWS call needs a permission** in `terraform/`, and the permission tests must see it.
- **A recipe is complete in its folder**: `app.py` (and its other files), `role.json`, `test_<name>.py`, `mocks`. It shares only
  `recipes/conftest.py`, and it needs a row in [recipes/README.md](recipes/README.md).
- **An expected failure stays strict.** `xfail` tests describe known gaps; when one starts to pass, remove the mark.
- **Do not clean `legacy/*/app.py`.** They are messy on purpose; the cleaned one is next to it.
