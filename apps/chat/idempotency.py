"""
Idempotent message creation.

Every message the app sends carries a ``client_message_id`` made on the
phone. A retry after a lost response, a double tap or a reconnect sends the
same id again; the database has a unique (room, sender, client_message_id)
constraint, so the second request returns the message that was already
stored instead of creating a duplicate - even when both requests arrive at
the same moment on different workers.
"""

from django.db import IntegrityError

from .models import Message


def clean_client_id(value):
    return str(value or "").strip()[:64]


def find_existing(room_id, sender, client_id):
    if not client_id:
        return None
    message = Message.all_objects.filter(room_id=room_id, sender=sender, client_message_id=client_id).first()
    if message is not None:
        message._was_duplicate = True
    return message


def create_once(room_id, sender, client_id, create):
    """
    Return the stored message for ``client_id`` or run ``create()`` (which
    must create it inside its own ``transaction.atomic()``). A concurrent
    duplicate that loses the race on the unique constraint gets the winner's
    message back instead of an error.
    """
    existing = find_existing(room_id, sender, client_id)
    if existing is not None:
        return existing
    try:
        return create()
    except IntegrityError:
        existing = find_existing(room_id, sender, client_id)
        if existing is None:
            raise
        return existing
