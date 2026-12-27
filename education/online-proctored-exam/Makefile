# Author: Animesh Kumar Dubey
.PHONY: install test python-test java-test frontend-test lint train up up-auth check down logs load faults
install:
	python -m pip install -e '.[test]'
	cd frontend && npm ci
test: python-test java-test frontend-test
python-test:
	coverage run -m pytest -q && coverage report
java-test:
	cd services/exam-service && mvn --batch-mode verify
	cd services/gateway && mvn --batch-mode verify
frontend-test:
	cd frontend && npm run coverage && npm run build
lint:
	ruff format --check src tests data-platform monitoring infra && ruff check src tests data-platform monitoring infra
train:
	python -m ai_risk.train
up:
	docker compose up --build -d --wait
up-auth:
	docker compose -f docker-compose.yml -f docker-compose.auth.yml up --build -d --wait
check:
	python3 infra/e2e/check_stack.py
down:
	docker compose down
	docker compose -p proctored-exam-faults down -v
logs:
	docker compose logs -f --tail=100
load:
	python3 infra/load/run_load.py
# A project of its own, because the database of the normal stack has one member for good. Its data stays.
faults: export COMPOSE_FILE = docker-compose.yml:docker-compose.faults.yml
faults: export COMPOSE_PROJECT_NAME = proctored-exam-faults
faults:
	docker compose -p proctored-exam-local down
	docker compose down -v
	docker compose up --build -d --wait
	python3 infra/faults/run_faults.py
