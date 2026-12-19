SHELL := /bin/bash
CONFIG ?= baseline
CONCURRENCY ?= 1

.PHONY: env up down health seed test eval load release-check clean rebuild-memory

env:
	@if [ ! -f .env ]; then \
		cp .env.example .env; \
		echo "Создан .env. Задайте LLM_API_KEY и параметры провайдера."; \
	else \
		echo ".env уже существует"; \
	fi

up:
	docker compose up -d --build db domain agent
	@echo "Ждём готовности агента..."
	@for i in $$(seq 1 60); do \
		curl -sf http://127.0.0.1:8000/health >/dev/null && break; \
		sleep 1; \
	done

down:
	docker compose down

health:
	@docker compose exec -T agent python -c "from nimbus.storage.db import healthcheck; print(healthcheck())"
	@curl -sf http://127.0.0.1:8100/health && echo
	@curl -sf http://127.0.0.1:8000/health && echo

seed:
	docker compose exec -T agent python -m nimbus.seed

rebuild-memory:
	docker compose exec -T agent python -m nimbus.seed --rebuild-memory

test:
	docker compose exec -T agent pytest -q

eval:
	docker compose exec -T agent python -m nimbus.evaluate --config $(CONFIG)

load:
	docker compose exec -T agent python -m nimbus.evaluate --load --config $(CONFIG) --concurrency $(CONCURRENCY)
	docker compose exec -T agent python -m nimbus.evaluate --load --config $(CONFIG) --concurrency $(CONCURRENCY)

release-check: test

clean:
	docker compose down -v

index:
	docker compose exec -T agent python -m nimbus.seed --skip-domain


