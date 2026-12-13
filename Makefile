.PHONY: install test lint eval web up check

install:
	python -m pip install -r requirements.txt -r requirements-dev.txt
	cd web && npm install

test:
	pytest

lint:
	ruff check klaus tests scripts

eval:
	python scripts/eval.py

web:
	bash scripts/start_local.sh

up:
	docker compose up --build

check:
	bash scripts/check.sh
