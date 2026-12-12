# Wallet consultation backend

A Django REST Framework starter for email-based accounts and wallet management.
Account creation provisions one wallet via a user-created signal. Balance changes
are performed by atomic wallet services; PostgreSQL row locks and database
constraints protect updates and the transaction ledger. SQLite is configured for
local development (its `select_for_update()` does not provide row-level locking).
The custom `User` model is the authentication identity. Customer-role users also
receive a separate `Customer` domain record; optional profile data belongs in a
one-to-one `UserProfile` rather than expanding the authentication model.
Domain models inherit a soft-delete base: `.delete()` marks records deleted,
default managers omit deleted rows, and `all_objects` can access retained rows.
Foreign keys use `PROTECT` so references are not cascaded away. All domain
models also have an independent `extra_data` JSON object. The `django-auditlog`
library records changes to the user, customer, profile, wallet, recharge, and
wallet transaction models; password hashes and last-login timestamps are
excluded. Application loggers emit account deletion and wallet/recharge events.
Accounts, wallets, recharges, and ledger entries are available in Django admin.
Wallet and financial records are read-only there to preserve service-layer
balance updates; deleted rows remain inspectable.

## Setup

```bash
uv sync
uv run python manage.py migrate
uv run python manage.py test
uv run python manage.py runserver
```

## API

All paths are prefixed with `/api/`.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `auth/register/` | Register a `USER` or `PROVIDER` account |
| POST | `auth/login/` | Obtain JWT access and refresh tokens using email and password |
| POST | `auth/token/refresh/` | Refresh an access token |
| GET | `wallet/` | Read the authenticated user's wallet |
| GET | `wallet/transactions/` | Read only the authenticated user's ledger entries |
| POST | `wallet/recharges/` | Start a pending recharge (USER accounts only) |
| POST | `wallet/recharges/callback/` | Mock callback with `reference`, `amount`, and `status` (`SUCCESS` or `FAILED`) |
| POST | `sessions/` | Create a consultation request with `per_minute_cost` (USER accounts only) |
| GET | `sessions/` | List only the authenticated user's sessions or provider's assigned sessions |
| GET | `sessions/{id}/` | Retrieve an owned or assigned session |
| POST | `sessions/{id}/assign/` | Assign a provider using `provider` (staff only) |
| POST | `sessions/{id}/accept/` | Accept an assigned session (assigned provider only) |
| POST | `sessions/{id}/start/` | Start an accepted session (owner only; requires five minutes' cost in wallet) |
| POST | `sessions/{id}/end/` | Complete an active session (owner or assigned provider) |

Recharge references are generated as UUIDs unless provided by the caller. A
callback checks the reference and exact decimal amount. Terminal recharge states
are immutable, and a successful callback credits the wallet and inserts the
ledger row in the same database transaction. The mock callback is intentionally
unauthenticated for local integration; a real payment integration must verify the
payment provider's signature before enabling this endpoint publicly.

Consultations follow `UNASSIGNED → ASSIGNED → ACCEPTED_BY_PROVIDER →
IN_PROGRESS → COMPLETED`. Session transitions are handled by a dedicated
service; lifecycle fields are read-only through the API and in admin. The
session's positive `per_minute_cost` is supplied when the user creates the
request, then cannot be changed after the session starts. Starting requires a
wallet balance of at least five times that cost, and a database constraint
prevents more than one active session per user. Ending records the actor and
duration, but periodic minute billing is not implemented in this stage.
Consultation records inherit the domain soft-delete fields and are audit
logged; admin access is read-only so lifecycle updates remain service-managed.
