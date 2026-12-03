.PHONY: install backend frontend check-attribution

install:
	cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
	cd frontend && npm ci

backend:
	cd backend && ./run.sh

frontend:
	cd frontend && npm run dev

# 词表归因：12 项离线单元测试 + 四条验收场景的 43 项 HTTP 断言（临时库、端口 8011）
check-attribution:
	cd backend && PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -v
	cd backend && ./scripts/run_scenario_checks.sh 8011
