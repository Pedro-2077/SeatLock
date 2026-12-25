import asyncio
from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.database import get_session
from app.models import Event, Reservation, Seat
from collections import defaultdict

app = FastAPI()

metrics = defaultdict(int)

# Schema

class CreateEventRequest(BaseModel):
    name: str
    seat_count: int

# Routes

@app.post("/events")
async def create_event(body: CreateEventRequest, session: AsyncSession = Depends(get_session)):

    event = Event(name=body.name)
    session.add(event)
    await session.flush()  

    seats = []

    for i in range(body.seat_count):

        seat = Seat(
            label=f"Seat {i + 1}", event_id=event.id
        )

        seats.append(seat)

    session.add_all(seats)
    await session.commit()

    #Concatenate

    labels = []

    for seat in seats:
        labels.append(seat.label)

    return {
        "event_id": event.id,
        "seat": labels
    }

@app.get("/events/{event_id}/seats")
async def list_seats(event_id: int, session: AsyncSession = Depends(get_session)):

    result = await session.execute(select(Seat).where(Seat.event_id == event_id))
    seats = result.scalars().all()

    response = []

    for seat in seats:
        response.append({
            "id": seat.id,
            "label": seat.label,
            "status": seat.status
        })

    return response

@app.post("/events/{event_id}/seats/{seat_id}/reserve")
async def reserve_seat(event_id: int, seat_id: int, session: AsyncSession = Depends(get_session)):

    metrics["unique_attempts"] += 1

    result = await session.execute(select(Seat).where(Seat.id == seat_id, Seat.event_id == event_id))
    seat = result.scalar_one_or_none()

    if not seat:
        raise HTTPException(status_code=404, detail="Seat not found")

    if seat.status != "available":
        metrics["unique_conflicts"] += 1
        raise HTTPException(status_code=409, detail="Seat is not available")

    await asyncio.sleep(0.1)

    seat.status = "reserved"
    session.add(Reservation(seat_id=seat.id))

    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        metrics["unique_conflicts"] += 1
        raise HTTPException(status_code=409, detail="Seat is already reserved")
    
    metrics["unique_successes"] += 1
    return {"seat_id": seat.id, "status": seat.status}



@app.post("/events/{event_id}/seats/{seat_id}/reserve-optimistic")
async def reserve_seat_optimistic(event_id: int, seat_id: int, session: AsyncSession = Depends(get_session)):

    metrics["optimistic_attempts"] += 1
    result = await session.execute(select(Seat).where(Seat.id == seat_id, Seat.event_id == event_id))
    seat = result.scalar_one_or_none()

    if not seat:
        raise HTTPException(status_code=404, detail="Seat not found")

    if seat.status != "available":
        metrics["optimistic_conflicts"] += 1
        raise HTTPException(status_code=409, detail="Seat is not available")

    current_version = seat.version

    await asyncio.sleep(0.1)

    update_result = await session.execute(
        update(Seat)
        .where(Seat.id == seat_id, Seat.version == current_version)
        .values(status="reserved", version=current_version + 1)
    )

    if update_result.rowcount == 0:
        await session.rollback()
        metrics["optimistic_conflicts"] += 1
        raise HTTPException(status_code=409, detail="Seat is already reserved")

    session.add(Reservation(seat_id=seat.id))

    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        metrics["optimistic_conflicts"] += 1
        raise HTTPException(status_code=409, detail="Seat is already reserved")

    metrics["optimistic_successes"] += 1
    return {"seat_id": seat.id, "status": "reserved"}


@app.post("/events/{event_id}/seats/{seat_id}/reserve-naive")
async def reserve_seat_naive(event_id: int, seat_id: int, session: AsyncSession = Depends(get_session)):
    # Versão DIDÁTICA e sem proteção: existe só para provar a race condition.
    result = await session.execute(select(Seat).where(Seat.id == seat_id, Seat.event_id == event_id))
    seat = result.scalar_one_or_none()

    if not seat:
        raise HTTPException(status_code=404, detail="Seat not found")

    if seat.status != "available":
        raise HTTPException(status_code=409, detail="Seat is not available")

    await asyncio.sleep(0.1)

    seat.status = "reserved"
    await session.commit()

    return {"seat_id": seat.id, "status": seat.status}


@app.get("/metrics")
async def get_metrics():
    return dict(metrics)