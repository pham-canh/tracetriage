.PHONY: test lint demo

test:
	.venv/bin/python -m pytest -q

lint:
	.venv/bin/ruff check src tests scripts
	.venv/bin/ruff format --check src tests scripts

demo:
	.venv/bin/python -m tracetriage --mode both --output evidence/runs.json
