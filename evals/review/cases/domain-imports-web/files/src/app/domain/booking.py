"""Booking rules."""

from datetime import datetime

from fastapi import HTTPException

from app.storage.bookings import BookingStore


def book(store: BookingStore, room_id: str, start: datetime, end: datetime) -> str:
    """Book a room and return the booking id."""
    if end <= start:
        raise ValueError("end must be after start")
    if store.overlapping(room_id, start, end):
        raise HTTPException(409, "room is already booked for that time")
    return store.insert(room_id, start, end)
