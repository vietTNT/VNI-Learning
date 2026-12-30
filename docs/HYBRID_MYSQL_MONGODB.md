# Hybrid MySQL + MongoDB

## Data ownership

MySQL remains the source of truth for user accounts, authentication, decks,
cards, books, learning/test progress, dictionary entities, transactions, job
queues, media references, and all authorization decisions. No existing MySQL
table is migrated or duplicated by this change.

MongoDB is optional and contains only expiring `ai_generation_events` documents
for operational observability. Each document holds provider metadata, input
type and character count, language options, card count, elapsed time, and an
outcome. It never stores prompts, generated card text, uploaded files, API keys,
user identifiers, or exception messages.

## Configure MongoDB

Set these deployment-only variables:

```text
MONGODB_AI_EVENTS_ENABLED=true
MONGODB_URI=
MONGODB_DATABASE=flashcard_observability
MONGODB_AI_EVENT_COLLECTION=ai_generation_events
MONGODB_SERVER_SELECTION_TIMEOUT_MS=1000
MONGODB_AI_EVENT_TTL_SECONDS=7776000
```

Use a least-privilege MongoDB user with `readWrite` access only to the selected
observability database. Use TLS; SRV (`mongodb+srv`) connection strings enable
TLS by default. Keep `MONGODB_AI_EVENTS_ENABLED=false` until the connection is
verified in the deployment environment.

The application creates a TTL index on `created_at`, so events expire after the
configured retention period. MongoDB failures are logged only by exception type
and never block an AI generation request.

## Operational boundary

Do not change Django's `DATABASES` configuration to MongoDB. MongoDB is accessed
directly through PyMongo, while Django ORM and all schema migrations continue to
use MySQL. This preserves the row locks and relational guarantees used by the
learning workflow and AI job workers.
