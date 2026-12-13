.PHONY: install test lint eval gate web up check

install:
	python -m pip install -r requirements.txt -r requirements-dev.txt
	python -m pip install --no-deps -e .
	cd web && npm install

test:
	pytest

lint:
	ruff check klaus tests scripts evals

eval:
	klaus eval

gate:
	python scripts/eval_gate.py

web:
	bash scripts/start_local.sh

up:
	docker compose up --build

check:
	bash scripts/check.sh
