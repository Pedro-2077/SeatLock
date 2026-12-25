# SeatLock

[![CI](https://github.com/Pedro-2077/SeatLock/actions/workflows/ci.yml/badge.svg)](https://github.com/Pedro-2077/SeatLock/actions/workflows/ci.yml)

🇺🇸 [Read in English](README.md)

Uma API de reserva de assentos que **prova, com um teste de carga real**, que nunca
vende o mesmo assento duas vezes — comparando duas estratégias diferentes de
controle de concorrência em Postgres.

## O problema

Duas requisições tentando reservar o mesmo assento, no mesmo instante, seguindo o
padrão clássico "ler → decidir → escrever":

```
Requisição A                          Requisição B
─────────────                         ─────────────
1. lê: assento.status = "available"
                                       2. lê: assento.status = "available"
3. escreve: assento.status = "reserved"
                                       4. escreve: assento.status = "reserved"

Resultado: as duas recebem "sucesso". O assento foi vendido duas vezes.
```

Isso é uma **race condition**: nenhuma linha de código, isolada, está errada — o bug
nasce da distância no tempo entre "ler" e "escrever", onde outra requisição consegue
se intrometer.

## O que este projeto demonstra

1. Uma versão **deliberadamente ingênua** do endpoint de reserva, sem nenhuma
   proteção — e a prova, com teste de carga real, de que ela realmente double-booka
   assentos sob concorrência.
2. Duas correções **independentes**, cada uma testada isoladamente e provada capaz
   de eliminar o bug:
   - **Constraint `UNIQUE`** no Postgres.
   - **Locking otimista** (coluna de versão + escrita condicional).

## Stack

- **FastAPI** (assíncrono) + **Uvicorn**
- **PostgreSQL 16**, via Docker Compose
- **SQLAlchemy 2.0** (ORM assíncrono, sintaxe `Mapped`/`mapped_column`) + driver `asyncpg`
- **Alembic** para migrations (com o template async)
- Script de carga com `httpx.AsyncClient` + `asyncio.gather`, disparando requisições
  concorrentes de verdade contra a própria API

## O bug, provado

O endpoint original, sem nenhuma proteção:

```python
@app.post("/events/{event_id}/seats/{seat_id}/reserve")
async def reserve_seat(event_id: int, seat_id: int, session: AsyncSession = Depends(get_session)):
    result = await session.execute(select(Seat).where(Seat.id == seat_id, Seat.event_id == event_id))
    seat = result.scalar_one_or_none()

    if not seat:
        raise HTTPException(status_code=404, detail="Seat not found")

    if seat.status != "available":
        raise HTTPException(status_code=409, detail="Seat is not available")

    await asyncio.sleep(0.1)  # simula a latência real que abre a "fresta" da race condition

    seat.status = "reserved"
    session.add(Reservation(seat_id=seat.id))
    await session.commit()

    return {"seat_id": seat.id, "status": seat.status}
```

Disparando 20 requisições concorrentes contra o **mesmo assento**:

```
Disparando 20 requisições simultâneas para reservar o assento 1001 do evento 2...
Total de requisições bem-sucedidas: 6
```

Confirmado direto no banco — 6 linhas de reserva confirmada, todas para o mesmo
assento, a milissegundos de distância uma da outra:

```
 id | seat_id |        reserved_at
----+---------+----------------------------
  1 |    1001 | 2026-09-07 17:31:05.873122
  3 |    1001 | 2026-09-07 17:31:06.152042
  2 |    1001 | 2026-09-07 17:31:06.150848
  4 |    1001 | 2026-09-07 17:31:06.235492
  5 |    1001 | 2026-09-07 17:31:06.266399
  6 |    1001 | 2026-09-07 17:31:06.267357
```

## Correção 1 — Constraint `UNIQUE`

A solução mais simples e "de produção real": uma restrição a nível de banco que
recusa fisicamente mais de uma reserva confirmada para o mesmo assento, não importa
quantas requisições cheguem ao mesmo tempo.

```python
class Reservation(Base):
    __tablename__ = "reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    seat_id: Mapped[int] = mapped_column(ForeignKey("seats.id"), unique=True)
    reserved_at: Mapped[datetime] = mapped_column(default=utc_now)
```

```python
try:
    await session.commit()
except IntegrityError:
    await session.rollback()
    raise HTTPException(status_code=409, detail="Seat is already reserved")
```

Resultado do mesmo teste de carga, contra `POST /events/{id}/seats/{id}/reserve`:

```
Total de requisições bem-sucedidas: 1
```

## Correção 2 — Locking otimista

Uma segunda estratégia, mais genérica — útil quando a invariante que se quer proteger
é mais complexa do que "não repita esse valor" (ex: um contador que nunca pode ficar
negativo). Em vez de confiar numa regra de unicidade, cada assento carrega um número
de versão; a escrita só é aceita se a versão ainda for a mesma que foi lida:

```python
class Seat(Base):
    __tablename__ = "seats"
    # ...
    version: Mapped[int] = mapped_column(default=0, server_default="0")
```

```python
current_version = seat.version
await asyncio.sleep(0.1)

update_result = await session.execute(
    update(Seat)
    .where(Seat.id == seat_id, Seat.version == current_version)
    .values(status="reserved", version=current_version + 1)
)

if update_result.rowcount == 0:
    await session.rollback()
    raise HTTPException(status_code=409, detail="Seat is already reserved")
```

`rowcount == 0` significa que a versão mudou entre a leitura e a escrita — outra
requisição já venceu a corrida. Resultado, contra `POST .../reserve-optimistic`:

```
Total de requisições bem-sucedidas: 1
```

## Comparando as duas estratégias

| | Constraint `UNIQUE` | Locking otimista (`version`) |
|---|---|---|
| Onde a regra é aplicada | Nível do banco (índice único) | Nível da aplicação (leitura + escrita condicional) |
| Simplicidade | Mais simples — uma linha no schema | Mais código, mais controle |
| Generaliza para invariantes complexas (ex: contador nunca negativo)? | Não | Sim |
| Portável entre bancos diferentes | Sim (padrão SQL) | Sim (não depende de recurso específico do Postgres) |
| Comportamento sob alta concorrência | Banco rejeita na hora da escrita | Uma tentativa "perdedora" precisa decidir se tenta de novo |

Nenhuma das duas "vence" universalmente — a escolha depende da invariante que se
precisa proteger. Este projeto implementa as duas de propósito, para comparar.

## Limitações conhecidas (trade-offs deliberados, não descuido)

- A constraint `UNIQUE` em `reservations.seat_id` significa que **um assento só pode
  ser reservado uma vez, para sempre** — não há fluxo de cancelamento implementado.
  Se o projeto ganhasse essa funcionalidade, essa constraint precisaria virar um
  índice único parcial (`WHERE status = 'confirmed'`) em vez de uma constraint simples.
- O endpoint `/metrics` guarda contadores **em memória** — eles zeram a cada reinício
  do servidor. Em produção, isso seria substituído por algo como Prometheus.

## Rodando localmente

```bash
python -m venv venv
venv\Scripts\Activate.ps1        # Windows PowerShell
pip install -r requirements.txt

docker compose up -d             # sobe o Postgres (porta 5433 no host)
alembic upgrade head             # cria as tabelas

uvicorn app.main:app --reload    # sobe a API em http://127.0.0.1:8000
```

Documentação interativa (Swagger UI): `http://127.0.0.1:8000/docs`

### Rodando os testes automatizados

```bash
cp .env.example .env   # aponta para o Postgres do docker-compose
pytest
```

Os testes disparam 20 requisições simultâneas contra o mesmo assento e conferem o
resultado: o endpoint ingênuo vende o assento mais de uma vez, e as duas correções
permitem exatamente uma reserva. Eles rodam a cada pull request no GitHub Actions.

![Saída do pytest: 4 testes passando](docs/img/pytest-passing.png)


### Rodando o teste de carga

```bash
python scripts/load_test.py
```

Edite a variável `reserve_path` em `scripts/load_test.py` para alternar entre
`"reserve"` (constraint única) e `"reserve-optimistic"` (locking otimista).

## Endpoints

![Documentação interativa da API (Swagger UI) com todos os endpoints](docs/img/swagger-docs.png)

| Método | Rota | Descrição |
|---|---|---|
| `POST` | `/events` | Cria um evento com N assentos |
| `GET` | `/events/{event_id}/seats` | Lista os assentos de um evento e seus status |
| `POST` | `/events/{event_id}/seats/{seat_id}/reserve-naive` | Reserva um assento **sem proteção** (só para demonstrar o bug) |
| `POST` | `/events/{event_id}/seats/{seat_id}/reserve` | Reserva um assento (estratégia: constraint única) |
| `POST` | `/events/{event_id}/seats/{seat_id}/reserve-optimistic` | Reserva um assento (estratégia: locking otimista) |
| `GET` | `/metrics` | Contadores de tentativas/sucessos/conflitos por estratégia |
