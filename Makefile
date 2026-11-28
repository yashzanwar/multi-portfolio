.PHONY: dev backend frontend test lint typecheck check install mac-build mac-install mac-run mac-uninstall

install:
	cd backend && python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
	cd frontend && npm install

backend:
	cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

frontend:
	cd frontend && npm run dev

test:
	cd backend && .venv/bin/python -m pytest tests -q
	cd frontend && npx vitest run

lint:
	cd backend && .venv/bin/ruff check src tests
	cd frontend && npx eslint src

typecheck:
	cd backend && .venv/bin/mypy src
	cd frontend && npx tsc --noEmit

check: lint typecheck test

types-generate:
	curl -s http://127.0.0.1:8000/openapi.json > /tmp/openapi.json && \
	cd frontend && npx openapi-typescript /tmp/openapi.json -o src/types/generated.ts

mac-build:
	cd frontend && npm run build
	cd macos && swift build -c release --product PortfolioMenuBarApp

mac-install:
	chmod +x macos/install-local.sh
	macos/install-local.sh

mac-run: mac-install
	open "$(HOME)/Applications/Portfolio.app"

mac-uninstall:
	rm -rf "$(HOME)/Applications/Portfolio.app"
	rm -rf "$(HOME)/Library/Application Support/Portfolio"
