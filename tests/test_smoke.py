from httpx import AsyncClient, ASGITransport

from app.main import app


async def test_metrics_responde_200():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resposta = await client.get("/metrics")

    assert resposta.status_code == 200