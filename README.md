# SeatLock

[![CI](https://github.com/Pedro-2077/SeatLock/actions/workflows/ci.yml/badge.svg)](https://github.com/Pedro-2077/SeatLock/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.13-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791)

🇧🇷 [Leia em português](README.pt-BR.md)

A seat-reservation API that **proves, with automated concurrency tests, that it never
sells the same seat twice**, by comparing two different concurrency-control strategies
on PostgreSQL.

## The problem

Two requests try to reserve the same seat at the same moment, following the classic
"read → decide → write" pattern:

```
Request A                             Request B
─────────                             ─────────
1. reads: seat.status = "available"
                                       2. reads: seat.status = "available"
3. writes: seat.status = "reserved"
                                       4. writes: seat.status = "reserved"

Result: both get "success". The seat was sold twice.
```

This is a **race condition**. No single line of code is wrong: the bug lives in the gap
between "read" and "write", where another request can slip in.

## What this project shows

1. A **deliberately naive** endpoint with no protection, and a test proving that it
   double-books a seat under concurrency.
2. Two fixes, each with its own test:
   - a **`UNIQUE` constraint** in PostgreSQL;
   - **optimistic locking** (a version column and a conditional write).

## Proof: the test suite

Every test fires **20 simultaneous requests at the same seat** and counts how many
succeed. A 0.1 s delay inside the endpoints widens the race window so the bug shows up
reliably.

| Route (`POST`) | Strategy | Expected successes (out of 20) | Test |
|---|---|---|---|
| `/reserve-naive` | none (on purpose) | **more than 1** (the bug) | `test_naive_endpoint_sells_the_same_seat_multiple_times` |
| `/reserve` | `UNIQUE` constraint | **exactly 1** | `test_unique_constraint_allows_only_one_reservation` |
| `/reserve-optimistic` | optimistic locking | **exactly 1** | `test_optimistic_locking_allows_only_one_reservation` |

The suite runs on every pull request and every push to `main` through GitHub Actions,
against a real PostgreSQL service container.

![pytest output: 4 tests passing](docs/img/pytest-passing.png)


## Fix 1: `UNIQUE` constraint

The database itself refuses a second reservation for the same seat, no matter how many
requests arrive at once:

```python
class Reservation(Base):
    __tablename__ = "reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    seat_id: Mapped[int] = mapped_column(ForeignKey("seats.id"), unique=True)
```

```python
try:
    await session.commit()
except IntegrityError:
    await session.rollback()
    raise HTTPException(status_code=409, detail="Seat is already reserved")
```

## Fix 2: optimistic locking

Each seat carries a version number. The write only succeeds if the version is still the
one that was read:

```python
update_result = await session.execute(
    update(Seat)
    .where(Seat.id == seat_id, Seat.version == current_version)
    .values(status="reserved", version=current_version + 1)
)

if update_result.rowcount == 0:
    await session.rollback()
    raise HTTPException(status_code=409, detail="Seat is already reserved")
```

`rowcount == 0` means the version changed between the read and the write: another
request already won the race. The `UNIQUE` constraint on `reservations.seat_id` stays in
place as a last line of defense.

## Comparing the two strategies

| | `UNIQUE` constraint | Optimistic locking (`version`) |
|---|---|---|
| Where the rule is enforced | Database (unique index) | Application (read + conditional write) |
| Simplicity | Simpler: one line in the schema | More code, more control |
| Works for complex invariants (e.g. a counter that must never go negative)? | No | Yes |
| Portable across databases | Yes (standard SQL) | Yes (no Postgres-specific feature) |
| Behavior under high concurrency | The database rejects at write time | A losing request must decide whether to retry |

Neither wins universally: the right choice depends on the invariant you need to protect.
This project implements both on purpose, so they can be compared.

## Stack

- **FastAPI** (async) + **Uvicorn**
- **PostgreSQL 16** via Docker Compose
- **SQLAlchemy 2.0** (async ORM) + **asyncpg**
- **Alembic** for migrations
- **pytest** + **pytest-asyncio** + **httpx** for the tests
- **GitHub Actions** for CI

## Running locally

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env              # points to the Postgres from docker-compose
docker compose up -d              # starts PostgreSQL (host port 5433)
alembic upgrade head              # creates the tables

uvicorn app.main:app --reload     # API at http://127.0.0.1:8000
```

Interactive docs (Swagger UI): `http://127.0.0.1:8000/docs`

### Running the tests

```bash
pytest
```

The tests need the database from `docker compose up -d` and create their own events in
it, so point `DATABASE_URL` at a throwaway database.

### Manual load test

```bash
python scripts/load_test.py
```

Edit `reserve_path` in `scripts/load_test.py` to switch between `reserve-naive`,
`reserve` and `reserve-optimistic`.

## Endpoints

![Interactive API docs (Swagger UI) listing all endpoints](docs/img/swagger-docs.png)


| Method | Route | Description |
|---|---|---|
| `POST` | `/events` | Creates an event with N seats |
| `GET` | `/events/{event_id}/seats` | Lists an event's seats and their status |
| `POST` | `/events/{event_id}/seats/{seat_id}/reserve-naive` | Reserves a seat with **no protection** (demo only) |
| `POST` | `/events/{event_id}/seats/{seat_id}/reserve` | Reserves a seat (`UNIQUE` constraint) |
| `POST` | `/events/{event_id}/seats/{seat_id}/reserve-optimistic` | Reserves a seat (optimistic locking) |
| `GET` | `/metrics` | Attempt/success/conflict counters per strategy |

## Known limitations (deliberate trade-offs)

- The `UNIQUE` constraint means a seat can be reserved **only once, forever**. There is
  no cancellation flow. If cancellation were added, the constraint would have to become
  a partial unique index (`WHERE status = 'confirmed'`).
- `/metrics` keeps counters **in memory**; they reset on every restart. In production
  this would be replaced by something like Prometheus.
- The `/reserve-naive` endpoint exists only to demonstrate the bug and would not ship in
  a real service.
