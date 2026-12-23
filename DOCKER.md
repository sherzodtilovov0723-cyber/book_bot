# Docker orqali ishga tushirish

Docker Engine/Desktop va Docker Compose v2 kerak.

## Birinchi ishga tushirish

1. `.env.example` dan `.env` faylini yarating. `.env` allaqachon bo‘lsa,
   ustidan yozmang. Quyidagi qiymatlarni to‘ldiring:
   - `BOT_TOKEN` — Telegram bot tokeni
   - `CHANNEL_ID` — kitoblar joylangan kanal IDsi
   - `ADMIN_IDS` — Telegram admin IDlari (vergul bilan ajrating)
   - `LOCAL_ADMIN_PASSWORD` — kuchli, noyob parol
2. Konfiguratsiyani tekshiring va konteynerni build qilib ishga tushiring:

   ```sh
   docker compose config --quiet
   docker compose up -d --build
   ```

Konteyner holati:

```sh
docker compose ps
```

Loglarni kuzatish:

```sh
docker compose logs -f bot
```

Web-admin lokal kompyuterda `http://127.0.0.1:8765` da ochiladi. Serverdan
tashqaridan kirish kerak bo‘lsa, `.env` dagi `LOCAL_ADMIN_BIND_ADDRESS` ni
`0.0.0.0` ga o‘zgartiring; portni internetga to‘g‘ridan-to‘g‘ri ochmang —
HTTPS reverse proxy va firewall bilan himoyalang. Telegram’dagi admin tugmasi
uchun `LOCAL_ADMIN_PUBLIC_URL` ni reverse proxy manziliga moslang.

## Ma’lumotlar va boshqaruv

SQLite bazasi loyihadagi `books.db` fayliga bind mount qilinadi. Konteyner qayta
yaratilganda baza saqlanadi; faylni o‘chirmang yoki almashtirmang. Zaxira olishdan
oldin botni to‘xtatib, `books.db` faylidan nusxa oling. Boshqa baza (masalan,
PostgreSQL) uchun `.env` dagi `DATABASE_URL` ni o‘rnating; tashqi PostgreSQL
serverining manzili konteyner ichidan ochiq bo‘lishi kerak.

Yangilash:

```sh
docker compose up -d --build
```

To‘xtatish (ma’lumotlar saqlanadi):

```sh
docker compose down
```

Konteynerning health holatini `docker compose ps` orqali tekshiring. `unhealthy`
bo‘lsa, sababini `docker compose logs --tail=200 bot` bilan ko‘ring.
