import random
import time
from django.contrib.auth.hashers import make_password
from django.utils import timezone
from apps.accounts.models import User, Contact, Profile
from apps.chat.models import ChatRoom, Participant, Message
from apps.chat.choices import RoomType
from apps.calls.models import Call, CallParticipant

random.seed(7)
N = 220
t = time.time()
pw = make_password("Load#12345")
users = User.objects.bulk_create([User(phone_number=f"+92300770{i:04d}", password=pw, is_active=True) for i in range(N)])
users = list(User.objects.order_by("id"))
for u in users:
    Profile.objects.get_or_create(user=u, defaults={"display_name": f"User {u.id}"})
Contact.objects.bulk_create([Contact(owner=u, contact_user=users[(i + k) % N], name=f"Friend {(i + k) % N}") for i, u in enumerate(users) for k in range(1, 21)])
rooms, parts = [], []
pairs = []
for i in range(0, N, 2):            # WS pairs: (0,1), (2,3) ...
    pairs.append((users[i], users[i + 1]))
for i, u in enumerate(users):        # + private chats with the next 8 people
    for k in (2, 3, 4, 5, 6, 7, 8, 9):
        if i % 2 == 0 or k > 2:
            pairs.append((u, users[(i + k) % N]))
seen = set(); uniq = []
for a, b in pairs:
    key = tuple(sorted((a.id, b.id)))
    if key not in seen:
        seen.add(key); uniq.append((a, b))
for a, b in uniq:
    rooms.append(ChatRoom(created_by=a, room_type=RoomType.PRIVATE))
rooms = ChatRoom.objects.bulk_create(rooms)
for room, (a, b) in zip(rooms, uniq):
    parts += [Participant(room=room, user=a), Participant(room=room, user=b)]
groups = ChatRoom.objects.bulk_create([ChatRoom(created_by=users[g * 20], room_type=RoomType.GROUP, name=f"Group {g}") for g in range(N // 20)])
for g, room in enumerate(groups):
    parts += [Participant(room=room, user=users[g * 20 + m], is_admin=m == 0) for m in range(20)]
Participant.objects.bulk_create(parts)
members = {}
for p in Participant.objects.values_list("room_id", "user_id"):
    members.setdefault(p[0], []).append(p[1])
now = timezone.now()
msgs = []
for room_id, ids in members.items():
    for j in range(30):
        msgs.append(Message(room_id=room_id, sender_id=ids[j % len(ids)], content=f"message {j} in room {room_id}"))
Message.objects.bulk_create(msgs, batch_size=5000)
calls = []
for room_id, ids in list(members.items())[: len(uniq)]:
    calls.append(Call(room_id=room_id, caller_id=ids[0], call_type="AUDIO", status="ENDED"))
calls = Call.objects.bulk_create(calls)
cps = []
for c in calls:
    for uid in members[c.room_id]:
        cps.append(CallParticipant(call=c, user_id=uid))
CallParticipant.objects.bulk_create(cps)
print(f"users {User.objects.count()} rooms {ChatRoom.objects.count()} messages {Message.objects.count()} contacts {Contact.objects.count()} calls {Call.objects.count()} in {time.time()-t:.0f}s")
