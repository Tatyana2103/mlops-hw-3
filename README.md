# NimbusDesk · ДЗ 3 по ML Ops

Агент поддержки отвечает по актуальным общедоступным документам, проверяет динамические данные через HTTP API NimbusDesk, запоминает явно заданные пользовательские предпочтения и создаёт обращения после отдельного подтверждения. Ответы отдаются через SSE.

модель (Qwen3-8B + BGE-M3 через Ollama), версии образов (pgvector/pgvector:pg16, python:3.12-slim, ollama 0.40.23)

 ### Запуск проекта

##### Требования

macOS (Apple Silicon) или Linux с GPU

Docker Desktop (или OrbStack/Colima)

Ollama (brew install ollama)

Python 3.12+ и uv (brew install uv)

## 1. Модели
bash
brew services start ollama
ollama pull qwen3:8b      # ~5.2 GB
ollama pull bge-m3        # ~1.2 GB

# Ollama должен слушать все интерфейсы, чтобы контейнер достучался
brew services stop ollama
OLLAMA_HOST=0.0.0.0:11434 ollama serve   # оставить окно открытым
Проверка: curl -s http://localhost:11434/v1/models.

## 2. Конфигурация

cd mlops-hw-3
make env.   # создаст .env из .env.example
В .env проверь:
dotenv
POSTGRES_USER=nimbus
POSTGRES_PASSWORD=nimbus
POSTGRES_DB=nimbusdesk
POSTGRES_HOST=db
POSTGRES_PORT=5432

TOKEN_ALICE=alice-token-dev
TOKEN_ANTON=anton-token-dev
TOKEN_OLGA=olga-token-dev
TOKEN_BORIS=boris-token-dev

DOMAIN_URL=http://domain:8100
DOMAIN_INTERNAL_SECRET=change-me

LLM_BASE_URL=http://host.docker.internal:11434/v1
LLM_API_KEY=local-no-key
LLM_MODEL=qwen3:8b

EMBEDDING_BASE_URL=http://host.docker.internal:11434/v1
EMBEDDING_API_KEY=local-no-key
EMBEDDING_MODEL=bge-m3:latest
EMBEDDING_DIM=1024

CONFIG=baseline
FAULT_LOST_WRITE_ONCE=0
FAULT_STALE_VECTOR_MEMORY=0

## 3. Запуск
bash
uv lock                          # если uv.lock ещё нет
make up                          # сборка и старт db, domain, agent
make health                      # проверка Postgres, pgvector, domain, agent
make seed                        # загрузка данных + индексация (19 документов)
Ожидаемо: seeded: identities=4 accounts=2 statuses=6 tickets=3 documents=27 public_current=19.

## 4. Проверка
bash
# ответ с источником
curl -N -X POST http://127.0.0.1:8000/chat \
  -H "Authorization: Bearer alice-token-dev" \
  -H "Content-Type: application/json" \
  -d '{"message":"Можно загрузить файл 800 МиБ на Team?"}'

# текущий тариф (через инструмент get_account)
curl -N -X POST http://127.0.0.1:8000/chat \
  -H "Authorization: Bearer alice-token-dev" \
  -H "Content-Type: application/json" \
  -d '{"message":"Какой у меня тариф?"}'

# память в новом диалоге
curl -X POST http://127.0.0.1:8000/memory \
  -H "Authorization: Bearer alice-token-dev" \
  -H "Content-Type: application/json" \
  -d '{"memory_key":"client_os","value":"Показывай инструкции для Linux"}'
curl -N -X POST http://127.0.0.1:8000/chat \
  -H "Authorization: Bearer alice-token-dev" \
  -H "Content-Type: application/json" \
  -d '{"message":"Для какой ОС я просил инструкции?"}'

# чужое обращение → 403
curl -o /dev/null -w "%{http_code}\n" \
  -H "Authorization: Bearer alice-token-dev" \
  http://127.0.0.1:8100/tickets/T200

## 5. Оценка и нагрузка
bash
make eval CONFIG=baseline      # 12 сценариев → results/eval-baseline.json
make eval CONFIG=candidate     # 12 сценариев → results/eval-candidate.json
make load CONFIG=baseline CONCURRENCY=1
make load CONFIG=baseline CONCURRENCY=4

## 6. Тесты
bash
docker compose exec -T agent pytest -q

## 7. Остановка
bash
make down        # остановить контейнеры (данные сохраняются)
make clean       # удалить тома (диалоги, индекс, память, обращения)