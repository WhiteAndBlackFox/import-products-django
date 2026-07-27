COMPOSE := docker compose --project-directory . -f docker/docker-compose.yml

.PHONY: up down migrate test run-import logs lint

.env:
	cp .env.example .env

up: .env
	$(COMPOSE) up -d --build

down: .env
	$(COMPOSE) down

migrate: .env
	$(COMPOSE) run --rm migrate

test: .env
	$(COMPOSE) run --rm web pytest

run-import: .env
	$(COMPOSE) run --rm web python manage.py import_items

logs: .env
	$(COMPOSE) logs -f

lint: .env
	$(COMPOSE) run --rm web ruff check .