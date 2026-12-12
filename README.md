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

Recharge references are generated as UUIDs unless provided by the caller. A
callback checks the reference and exact decimal amount. Terminal recharge states
are immutable, and a successful callback credits the wallet and inserts the
ledger row in the same database transaction. The mock callback is intentionally
unauthenticated for local integration; a real payment integration must verify the
payment provider's signature before enabling this endpoint publicly.

The `consultations` and `billing` apps are registered as empty foundations;
consultation billing is not implemented in this stage.