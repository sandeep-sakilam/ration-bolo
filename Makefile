PY ?= $(shell [ -x .venv/bin/python ] && echo .venv/bin/python || echo python3)

.PHONY: pptx install lint format-check format typecheck test check e2e test-pg run docker-up fresh-clone-check test-pg acceptance loc e2e-pg deck offscript loadtest numbers

install:
	$(PY) -m pip install -r requirements-dev.txt

lint:
	$(PY) -m ruff check .

format-check:
	$(PY) -m ruff format --check .

format:
	$(PY) -m ruff format .
	$(PY) -m ruff check --fix .

typecheck:
	$(PY) -m mypy

test:
	$(PY) -m pytest

check: lint format-check typecheck test

e2e:
	$(PY) -m pytest tests/e2e -o addopts="-q"

run:
	$(PY) -m uvicorn --factory app.main:create_app --reload --port 8000

docker-up:
	docker compose up --build

# Run the unit tests against PostgreSQL (needs a reachable server).
TEST_DATABASE_URL ?= postgresql://rb:rb@localhost:5432/rb_test
test-pg:
	TEST_DATABASE_URL=$(TEST_DATABASE_URL) $(PY) -m pytest

# Acceptance: browser flows (SPEC "Done when"), PostgreSQL run, fresh-clone Docker check.
acceptance: e2e test-pg

fresh-clone-check:
	scripts/check_fresh_clone.sh

loc:
	$(PY) scripts/count_loc.py | tail -1

E2E_DATABASE_URL ?= postgresql://rb:rb@localhost:5432/rb_e2e
e2e-pg:
	E2E_DATABASE_URL=$(E2E_DATABASE_URL) $(PY) -m pytest tests/e2e -o addopts="-q"

deck:  ## jury deck: PDF and PowerPoint from docs/deck.html and app/numbers.json
	$(PY) scripts/build_deck.py
	$(PY) scripts/build_pptx.py

pptx:  ## jury deck as PowerPoint only: docs/Ration-Bolo-Deck.pptx
	$(PY) scripts/build_pptx.py

offscript:  ## off-script understanding report (F49): docs/eval/OFFSCRIPT.md
	$(PY) scripts/offscript.py

loadtest:  ## load test (F51): docs/eval/LOADTEST.md
	$(PY) scripts/loadtest.py

numbers:  ## computed numbers for "How it decides" and the deck (F53): app/numbers.json
	$(PY) scripts/build_numbers.py --e2e
