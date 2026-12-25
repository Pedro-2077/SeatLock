import asyncio

from httpx import AsyncClient, ASGITransport

from app.main import app

REQUISICOES = 20


async def disparar_reservas(rota: str) -> int:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        evento = await client.post("/events", json={"name": "Teste", "seat_count": 1})
        event_id = evento.json()["event_id"]

        assentos = await client.get(f"/events/{event_id}/seats")
        seat_id = assentos.json()[0]["id"]

        chamadas = [
            client.post(f"/events/{event_id}/seats/{seat_id}/{rota}")
            for _ in range(REQUISICOES)
        ]
        respostas = await asyncio.gather(*chamadas)

    return sum(1 for r in respostas if r.status_code == 200)


async def test_endpoint_ingenuo_vende_o_mesmo_assento_varias_vezes():
    sucessos = await disparar_reservas("reserve-naive")
    assert sucessos > 1


async def test_constraint_unique_permite_so_uma_reserva():
    sucessos = await disparar_reservas("reserve")
    assert sucessos == 1

async def test_locking_otimista_permite_so_uma_reserva():
    sucessos = await disparar_reservas("reserve-optimistic")
    assert sucessos == 1