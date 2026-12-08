.PHONY: up lite demo preview init verify config test node-runtime test-node-runtime sync-node-runtime
up: init
	docker compose up --build -d
lite:
	docker compose -p traceforge-lite -f docker-compose.lite.yml up --build -d
demo: init
	docker compose --profile demo up --build -d
	@echo "Open http://localhost:3000 to try TraceForge."
preview: init
	docker compose -f docker-compose.yml -f docker-compose.preview.yml --profile demo up --build -d
	@echo "Open http://localhost:3000/workspace to test without signing in."
init:
	@if [ ! -e .env ]; then \
		settings=$$(for key in TRACEFORGE_TOKEN CLICKHOUSE_PASSWORD CLICKHOUSE_READER_PASSWORD POSTGRES_PASSWORD; do \
			value=$$(openssl rand -hex 32) || exit 1; \
			printf '%s=%s\n' "$$key" "$$value"; \
		done) || exit 1; \
		(umask 077; set -C; printf '%s\n' "$$settings" > .env); \
	fi
verify:
	python3 scripts/verify.py
config:
	docker compose --env-file .env.example --profile demo config --quiet
test:
	python3 -m pytest -q tests
node-runtime:
	docker build -t traceforge-node:22 runtimes/node
test-node-runtime: node-runtime
	docker run --rm --network none --mount "type=bind,source=$(CURDIR)/runtimes/node/smoke.cjs,target=/app/smoke.cjs,readonly" traceforge-node:22 node /app/smoke.cjs

sync-node-runtime:
	cp runtimes/node/preload.cjs apps/web/public/traceforge.cjs
