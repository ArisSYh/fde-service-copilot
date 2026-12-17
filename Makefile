.PHONY: install test run eval docker mcp-install mcp-test mcp-run

MCP_PYTHON ?= python3.14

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

mcp-install:
	$(MCP_PYTHON) -m venv .venv-mcp
	.venv-mcp/bin/python -m pip install --upgrade pip setuptools wheel
	.venv-mcp/bin/pip install -e ".[dev,mcp]"

mcp-test:
	.venv-mcp/bin/python -m pytest -q tests/test_mcp.py

mcp-run:
	.venv-mcp/bin/copilot-mcp
