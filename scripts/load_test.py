import asyncio
import httpx


BASE_URL = "http://127.0.0.1:8000"
CONCURRENT_REQUESTS = 20
reserve_path = "reserve-optimistic" #

async def main():
    async with httpx.AsyncClient(base_url=BASE_URL) as client:
        create_event_response = await client.post("/events", json={"name": "Test Event", "seat_count": 1})
        event_id = create_event_response.json()["event_id"]

        seat_response = await client.get(f"/events/{event_id}/seats")
        seat_id = seat_response.json()[0]["id"]

        print(f"Disparando {CONCURRENT_REQUESTS} requisições simultâneas para reservar o assento {seat_id} do evento {event_id}...")

        requests = []

        for _ in range(CONCURRENT_REQUESTS):
            request = client.post(
                f"/events/{event_id}/seats/{seat_id}/{reserve_path}"
            )

            requests.append(request)

        responses = await asyncio.gather(*requests)

        sucesses = []

        for response in responses:
            if response.status_code == 200:
                sucesses.append(response)

        print(f"Total de requisições bem-sucedidas: {len(sucesses)}")

asyncio.run(main())