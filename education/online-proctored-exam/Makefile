# Author: Animesh Kumar Dubey
.PHONY: install test python-test java-test frontend-test lint train up up-auth check down logs load
install:
	python -m pip install -e '.[test]'
	cd frontend && npm ci
test: python-test java-test frontend-test
python-test:
	coverage run -m pytest -q && coverage report --fail-under=90
java-test:
	cd services/exam-service && mvn --batch-mode verify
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
logs:
	docker compose logs -f --tail=100
load:
	k6 run load/exam_day.js
