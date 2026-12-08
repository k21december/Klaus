.PHONY: install test lint eval web up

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
	python -m klaus.web

up:
	docker compose up --build
