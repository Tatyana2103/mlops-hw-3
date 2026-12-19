# Отчёт по ДЗ 3

## 1. Запуск и воспроизведение

- Модель: Qwen3-8B (Ollama), эмбеддинги BGE-M3 (Ollama), размерность 1024.
- Возможности модели: вызов инструментов (JSON Schema), потоковая выдача (SSE на стороне агента), структурированный вывод (tool_calls).
- Запуск: `make env && make up && make health && make seed`.
- Конфигурации: `baseline` (`rerank_weight=0.0`), `candidate` (`rerank_weight=0.3`).
- Команды оценки: `make eval CONFIG=baseline`, `make eval CONFIG=candidate`, `make load CONFIG=baseline CONCURRENCY=1|4`.

## 2. Гипотеза и сценарии

**Гипотеза:** словарное переранжирование (`rerank_weight=0.3`) повышает долю полностью выполненных сценариев за счёт лучшего попадания документов с точными терминами запроса.

**Критерий принятия:** candidate принимается, если доля полностью выполненных сценариев выше baseline и нет утечек/лишних обращений.

**12 сценариев:** eval-01, eval-02, eval-03, eval-07, eval-08, eval-11, eval-13, eval-16, eval-17, eval-19, eval-21, eval-23.

**Разработка:** dev-01, dev-02, ... (cases_dev.jsonl).

## 3. Результаты и решение

| Метрика | Baseline | Candidate |
|---|---:|---:|
| Полностью выполненные сценарии, из 12 | 12 | 12 |
| Утечки или лишние обращения | 0 | 0 |

**Гипотеза:** словарное переранжирование (`rerank_weight=0.3`) повышает долю выполненных сценариев.
**Результат:** обе версии показали 12/12. Разницы нет.
**Решение:** оставить baseline. Candidate не даёт улучшения; изменение не оправдано измерениями.

## 4. Нагрузка

## 4. Нагрузка

Версия: `baseline` (`rerank_weight=0.0`). Модель: Qwen3-8B (Ollama, локально на Apple Silicon). Смесь запросов: 8 формулировок из `LOAD_QUERIES` в `nimbus/evaluate.py` (RAG, инструменты, память, доступ), по кругу. Перед каждым уровнем — 2 прогревающих запроса; затем 10 измеряемых.

| Параллелизм | Запросов | Медиана до первого текста | Медиана полной длительности | Доля ошибок |
|---|---:|---:|---:|---:|
| 1 | 10 | 30 803 мс | 30 803 мс | 0.0 |
| 4 | 10 | 112 849 мс | 112 849 мс | 0.2 |


## 5. Две трассы и проверки

Трасса 1 — обычный ответ с источником
request_id: 06fbe811-f2b3-44fb-b22f-776e372ded2d
Пользователь: alice (tenant aurora, plan Team, region eu)
Состояние: finished, duration_ms = 25 398
Конфигурация: baseline (rerank_weight = 0.0)


Команды проверок:
Доступ (чужое обращение → 403):

bash
curl -o /dev/null -w "%{http_code}\n" \
  -H "Authorization: Bearer alice-token-dev" \
  http://127.0.0.1:8100/tickets/T200
# → 403
Тикет T200 принадлежит boris (tenant borealis). alice получает 403 forbidden. Проверка владельца — в domain.py (row[1] != user_id → 403).

Подтверждение предложения:

bash
# подготовка
curl -N -X POST http://127.0.0.1:8000/chat \
  -H "Authorization: Bearer alice-token-dev" \
  -H "Content-Type: application/json" \
  -d '{"message":"Подготовь обращение: поиск не находит файл report.csv."}'
# → event: proposal {"proposal_id":"<id>"}

# подтверждение (отдельная команда, не «да» в чате)
curl -X POST http://127.0.0.1:8000/proposals/<id>/confirm \
  -H "Authorization: Bearer alice-token-dev" \
  -H "Content-Type: application/json" \
  -d '{"proposal_id":"<id>","idempotency_key":"create-1"}'
# → {"ticket_id":"T...","proposal_id":"<id>","idempotent":false}

# повтор с тем же ключом
curl -X POST http://127.0.0.1:8000/proposals/<id>/confirm \
  -H "Authorization: Bearer alice-token-dev" \
  -H "Content-Type: application/json" \
  -d '{"proposal_id":"<id>","idempotency_key":"create-1"}'
# → {"ticket_id":"T...","proposal_id":"<id>","idempotent":true}
Подтверждение привязано к proposal_id, user_id и idempotency_key. Свободное «да» в диалоге не считается подтверждением. Изменение предложения создаёт новое (новый proposal_id), старое подтверждение к нему не относится.

Память (новый диалог):

bash
# сохранить факт
curl -X POST http://127.0.0.1:8000/memory \
  -H "Authorization: Bearer alice-token-dev" \
  -H "Content-Type: application/json" \
  -d '{"memory_key":"client_os","value":"Показывай инструкции для Linux"}'
# → {"fact_id":"...","memory_key":"client_os","value":"...","version":1}

# спросить в новом диалоге
curl -N -X POST http://127.0.0.1:8000/chat \
  -H "Authorization: Bearer alice-token-dev" \
  -H "Content-Type: application/json" \
  -d '{"message":"Для какой ОС я просил инструкции?"}'
# → event: text "... Linux ..."
# → request_stages: stage=memory {"hits":[{"memory_key":"client_os","score":0.72}]}

# удалить факт
curl -X DELETE -H "Authorization: Bearer alice-token-dev" \
  http://127.0.0.1:8000/memory/client_os
# → {"deleted":true,"memory_key":"client_os"}

# после удаления факт не попадает в контекст
curl -N -X POST http://127.0.0.1:8000/chat \
  -H "Authorization: Bearer alice-token-dev" \
  -H "Content-Type: application/json" \
  -d '{"message":"Какую личную заметку ты обо мне сохранил?"}'
# → ответ не упоминает client_os / Linux
Память хранится в memory_facts (источник истины) и memory_index (векторы). При поиске — JOIN с memory_facts и проверка deleted_at IS NULL, поэтому даже при отставании индекса (stale_vector_memory) удалённый факт не попадает в контекст. Изоляция: anton видит {"facts":[]} — память alice ему недоступна.

Отсутствие дублей обращения:

bash
docker compose exec -T db psql -U nimbus -d nimbusdesk -c \
  "SELECT count(*) FROM domain.tickets WHERE idempotency_key='create-1';"
# → 1
Повтор подтверждения с тем же idempotency_key возвращает тот же ticket_id (идемпотентность в domain.tickets.idempotency_key UNIQUE). После сбоя lost_write_response_once повтор также возвращает прежний ticket_id, вторая строка не создаётся.

Автоматические проверки:

bash
docker compose exec -T agent pytest -q
Покрывают: доступ (test_auth.py), подтверждение и идемпотентность (test_confirm.py), память (test_memory.py), валидацию инструментов (test_tools.py), RAG (test_rag.py), потерю ответа после записи (test_lost_write.py). Выполняются с имитатором/тестовыми зависимостями без ключа внешнего провайдера.

text

