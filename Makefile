.PHONY: install test run eval docker

install:
	python3 -m venv .venv
	.venv/bin/python -m pip install --upgrade pip setuptools wheel
	.venv/bin/pip install -e ".[dev]"

test:
	.venv/bin/python -m pytest -q

run:
	.venv/bin/copilot-serve

eval:
	.venv/bin/python scripts/run_eval.py

docker:
	docker compose up --build
