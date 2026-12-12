# Load tests (k6)

Run against a **copy** of MHTalk, never the live server (other sites share it).

    # 1. A copy with data: 220 users (+92300770NNNN / Load#12345), chats, messages, calls
    python manage.py migrate && python manage.py shell < loadtest/seed.py
    # 2. All virtual users come from one IP: raise the sign-in rate limits for the copy
    export THROTTLE_LOGIN=1000000/min THROTTLE_LOGIN_ACCOUNT=1000000/min THROTTLE_USER=1000000/min
    # 3. HTTP: login, chat list, contacts, messages, call history, send a message
    k6 run -e BASE_URL=http://127.0.0.1:8001 -e VUS=100 loadtest/http.js
    # 4. WebSockets: users in pairs send a message every ~2 s, partner measures delivery
    k6 run -e BASE_URL=http://127.0.0.1:8001 -e VUS=200 loadtest/ws.js
