.PHONY: up down logs test-unit test-contracts test-frontend test-e2e smoke drill eval
up: ; cp -n .env.example .env || true; docker compose up --build -d
down: ; docker compose down
logs: ; docker compose logs -f --tail=100
test-contracts: ; python -m pytest tests/contracts -q
test-unit: ; python -m pytest tests/unit/common -q && python -m pytest tests/unit/analysis -q && python -m pytest tests/unit/control -q
test-frontend: ; cd frontend && npm test
test-e2e: ; cd tests/e2e && python -m pytest -q
smoke: ; python scripts/smoke_test.py http://localhost:8080
drill: ; python scripts/smoke_test.py http://localhost:8080 --drill
eval: ; python evaluation/run_evaluation.py --orders 5
