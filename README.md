# Wallet and Consultation Backend

A Django REST Framework API for email-based user/provider accounts, wallets,
recharges, consultations, and synchronous per-minute session billing.

## Technology and architecture

- Python 3.12+
- Django 6.1 and Django REST Framework
- Simple JWT for API authentication
- SQLite for local development; transaction row locks require PostgreSQL for
  production-grade concurrent billing
- `django-auditlog` for domain change history

The custom account model is the identity for users and providers. New accounts
receive a wallet through a user-created signal. Wallet balance changes go
through atomic wallet services and create immutable-purpose ledger entries.
Consultation state transitions and billing are implemented in service layers;
API serializers do not permit direct lifecycle or billing-counter updates.
Domain models inherit the project's soft-delete fields and preserve related
records with `PROTECT` relationships.

## Prerequisites and setup

Install Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). From the
repository root:

```bash
uv venv
source .venv/bin/activate
uv sync
uv run python manage.py migrate
uv run python manage.py runserver
```

Run the complete test suite with:

```bash
uv run python manage.py test
```

## Environment variables

The application reads these optional variables. Defaults are intended only for
local development.

| Variable | Purpose | Default |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | Django signing key | Development-only placeholder |
| `DJANGO_DEBUG` | Enable debug mode (`true`/`false`) | `true` |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated host names | Empty |
| `DJANGO_SQLITE_PATH` | SQLite database file path | `db.sqlite3` in the repository root |

Example:

```bash
export DJANGO_SECRET_KEY='replace-with-a-private-random-value'
export DJANGO_DEBUG=false
export DJANGO_ALLOWED_HOSTS='localhost,127.0.0.1'
export DJANGO_SQLITE_PATH="$PWD/db.sqlite3"
```

Do not use the development secret or SQLite configuration for a public
production deployment. The settings currently configure SQLite only; use a
PostgreSQL database configuration and driver before relying on row-level locks
in a concurrent production environment.

## Database and migrations

Local development uses SQLite at `DJANGO_SQLITE_PATH` (or `db.sqlite3` in the
repository root). Apply migrations after pulling changes:

```bash
uv run python manage.py makemigrations
uv run python manage.py migrate
uv run python manage.py showmigrations
```

The wallet enforces a nonnegative balance. Billing takes locks on the
consultation session and wallet inside a transaction. SQLite does not provide
the row-level locking semantics needed to prove safe concurrent billing; the
unique database constraint on session/minute remains active on SQLite.

## API

All API paths are prefixed with `/api/`. Protected endpoints require
`Authorization: Bearer <access-token>`.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/auth/register/` | Register a `USER` or `PROVIDER` account |
| POST | `/api/auth/login/` | Obtain JWT access and refresh tokens with email/password |
| POST | `/api/auth/token/refresh/` | Refresh an access token |
| GET | `/api/wallet/` | Read the authenticated user's wallet |
| GET | `/api/wallet/transactions/` | Read the authenticated user's wallet ledger |
| POST | `/api/wallet/recharges/` | Create a pending recharge (`USER` only) |
| POST | `/api/wallet/recharges/callback/` | Mock callback with `reference`, `amount`, `status` |
| POST | `/api/sessions/` | Create a consultation with `per_minute_cost` (`USER` only) |
| GET | `/api/sessions/` | List the caller's sessions or assigned provider sessions |
| GET | `/api/sessions/{id}/` | Retrieve an owned or assigned session |
| POST | `/api/sessions/{id}/assign/` | Assign provider using `provider` (staff only) |
| POST | `/api/sessions/{id}/accept/` | Accept an assigned session (assigned provider only) |
| POST | `/api/sessions/{id}/start/` | Start an accepted session (owner only) |
| POST | `/api/sessions/{id}/bill/` | Bill completed elapsed minutes (owner, assigned provider, or staff) |
| POST | `/api/sessions/{id}/end/` | Bill final completed minutes and end (owner or assigned provider) |

The recharge callback accepts `SUCCESS` or `FAILED`. It is intentionally an
unauthenticated local mock; a real payment integration must verify the payment
provider's signature before exposing a callback publicly.

### Sample workflow

1. Register/login as a user and recharge the wallet. In local development, the
   mock callback can complete a recharge.
2. Create a consultation:

   ```http
   POST /api/sessions/
   Authorization: Bearer <user-access-token>
   Content-Type: application/json

   {"per_minute_cost": "50.00"}
   ```

3. Staff assigns a provider with `POST /api/sessions/{id}/assign/` and body
   `{"provider": <provider-user-id>}`. The provider accepts using
   `POST /api/sessions/{id}/accept/`.
4. The user starts with `POST /api/sessions/{id}/start/`. The wallet must hold
   at least five times the session's fixed per-minute rate.
5. Trigger `POST /api/sessions/{id}/bill/` periodically while the session is
   active. Only complete elapsed minutes are charged. The same minute cannot
   be charged twice.
6. Either party can call `POST /api/sessions/{id}/end/`; it bills all final
   complete minutes before ending. If the wallet cannot pay the next due
   minute, billing ends the session as `SYSTEM` with
   `INSUFFICIENT_BALANCE`.

## Session state diagram

```mermaid
stateDiagram-v2
    [*] --> UNASSIGNED
    UNASSIGNED --> ASSIGNED: staff assigns provider
    ASSIGNED --> ACCEPTED_BY_PROVIDER: assigned provider accepts
    ACCEPTED_BY_PROVIDER --> IN_PROGRESS: owner starts / balance check passes
    IN_PROGRESS --> COMPLETED: user or provider ends
    IN_PROGRESS --> COMPLETED: system / INSUFFICIENT_BALANCE
```

No cancellation endpoint is implemented in this stage. Invalid lifecycle
transitions are rejected by the transition/billing services.

## Entity relationship diagram

`RechargeTransaction` below refers to the existing `Recharge` model.

```mermaid
erDiagram
    User ||--|| Wallet : owns
    Wallet ||--o{ WalletTransaction : records
    User ||--o{ RechargeTransaction : requests
    User ||--o{ ConsultationSession : owns
    User o|--o{ ConsultationSession : provides
    ConsultationSession ||--o{ BillingTransaction : billed_by
    Wallet ||--o{ BillingTransaction : receives_debits

    User {
        bigint id PK
        string email
        string role
    }
    Wallet {
        bigint id PK
        bigint user_id FK
        decimal balance
    }
    WalletTransaction {
        bigint id PK
        bigint wallet_id FK
        decimal amount
        string reference UK
        string status
    }
    RechargeTransaction {
        bigint id PK
        bigint user_id FK
        decimal amount
        string reference UK
        string status
    }
    ConsultationSession {
        bigint id PK
        bigint user_id FK
        bigint provider_id FK
        decimal per_minute_cost
        int billed_minutes
        decimal total_amount_billed
        string status
    }
    BillingTransaction {
        bigint id PK
        bigint consultation_session_id FK
        bigint wallet_id FK
        int minute_number
        decimal amount
        string status
    }
```

## Billing and implementation decisions

- **Service layer:** state changes, billing, and wallet changes are coordinated
  in transactional services rather than exposed as writable serializer fields.
- **Money representation:** rates, charges, and wallet balances use
  `DecimalField`/`Decimal`; billing does not use floating-point amounts.
- **Recharge idempotency:** the callback locks the recharge row, ignores
  terminal recharge states, and creates the wallet ledger entry with a unique
  reference in the same transaction.
- **Billing idempotency:** each billed minute has a
  `BillingTransaction(consultation_session, minute_number)` unique constraint.
  The service locks the session and wallet and uses a deterministic unique
  wallet-ledger reference for each minute.
- **Atomicity and balance protection:** the billing record, wallet debit,
  session counters, and any system termination are committed together.
  Insufficient funds create no debit for that minute; prior successful minute
  charges remain committed.
- **State enforcement:** transitions verify current state, role, and ownership.
  A partial unique constraint and an application check prevent multiple
  `IN_PROGRESS` sessions per user. Session pricing is fixed after start.
- **Duration tracking:** `actual_duration_seconds` is elapsed talk time;
  `billed_minutes` counts successfully charged complete minutes. Incomplete
  minutes are not charged.
- **Synchronous billing:** callers can trigger the billing operation directly.
  A background worker is unnecessary for this assignment, but a scheduler can
  call the same service later.
- **Concurrency limitation:** row-lock behavior and simultaneous-request
  concurrency tests require PostgreSQL; the project's default SQLite test
  environment cannot reliably demonstrate that behavior.

## AI assistance

AI tools assisted with implementation, tests, and documentation. The changes
were reviewed and validated with the Django test suite; all 69 tests passed.
