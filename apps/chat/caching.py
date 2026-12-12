"""
Redis caching for read-heavy, rarely-changing chat data.

``Recent stickers`` and ``Recent GIFs`` scan a user's whole message history,
are opened every time the emoji panel opens, and only change when a sticker
or GIF is sent, deleted or hidden. They are cached per user for 10 minutes
and the cache is dropped (for everyone in the chat) on every such write, so
the answer is never stale.

Not cached on purpose: the chat list, messages, contacts and profiles change
all the time (presence, receipts, names) and are already a constant handful
of queries each (apps/chat/tests/test_query_counts.py).
"""

from django.core.cache import cache
from django.db.models.signals import post_delete, post_save

RECENT_TTL = 600  # seconds
KEYS = ("recent-stickers", "recent-gifs")


def recent_key(kind, user_id):
    return f"chat:{kind}:{user_id}"


def cached_recent(kind, user_id, build):
    """Return the cached payload for (kind, user) or build and store it."""
    key = recent_key(kind, user_id)
    value = cache.get(key)
    if value is None:
        value = build()
        cache.set(key, value, RECENT_TTL)
    return value


def forget_recent(user_ids):
    keys = [recent_key(kind, user_id) for user_id in user_ids for kind in KEYS]
    if keys:
        cache.delete_many(keys)


def _is_sticker_or_gif(message):
    from .choices import MessageType
    from .gifs import GIF_PREFIX

    return message.message_type == MessageType.STICKER or str(message.content or "").startswith(GIF_PREFIX)


def _message_changed(sender, instance, **kwargs):
    if _is_sticker_or_gif(instance):
        from .models import Participant

        forget_recent(Participant.objects.filter(room_id=instance.room_id).values_list("user_id", flat=True))


def _hidden_for_user(sender, instance, **kwargs):
    # "Delete for me" hides one message for one user.
    forget_recent([instance.user_id])


def _membership_changed(sender, instance, **kwargs):
    # Joining or leaving a chat changes which stickers/GIFs you can see.
    forget_recent([instance.user_id])


def connect():
    from .models import Attachment, DeletedMessage, Message, Participant

    for signal in (post_save, post_delete):
        signal.connect(_message_changed, sender=Message, dispatch_uid=f"recent-msg-{signal}")
        signal.connect(_hidden_for_user, sender=DeletedMessage, dispatch_uid=f"recent-del-{signal}")
        signal.connect(_membership_changed, sender=Participant, dispatch_uid=f"recent-part-{signal}")
    # A sticker's file is attached right after its message row is created.
    post_save.connect(
        lambda sender, instance, **kw: _message_changed(sender, instance.message),
        sender=Attachment,
        dispatch_uid="recent-attachment",
        weak=False,
    )
