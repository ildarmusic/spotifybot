import asyncpg

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS subscribers(
  user_id BIGINT PRIMARY KEY,
  username TEXT,
  fullname TEXT NOT NULL,
  active BOOLEAN NOT NULL DEFAULT TRUE,
  registered_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS broadcasts(
  id BIGSERIAL PRIMARY KEY,
  text TEXT NOT NULL,
  admin_chat_id BIGINT NOT NULL,
  admin_message_id BIGINT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS delivery(
  broadcast_id BIGINT NOT NULL REFERENCES broadcasts(id) ON DELETE CASCADE,
  user_id BIGINT NOT NULL REFERENCES subscribers(user_id) ON DELETE CASCADE,
  delivered BOOLEAN NOT NULL DEFAULT FALSE,
  paid BOOLEAN NOT NULL DEFAULT FALSE,
  error_text TEXT,
  paid_at TIMESTAMPTZ,
  PRIMARY KEY (broadcast_id, user_id)
);
"""

class DB:
    def __init__(self, dsn: str):
        self.dsn = dsn
        self.pool: asyncpg.Pool | None = None

    async def connect(self):
        self.pool = await asyncpg.create_pool(dsn=self.dsn, min_size=1, max_size=5)
        async with self.pool.acquire() as con:
            await con.execute(CREATE_SQL)

    async def upsert_subscriber(self, user_id: int, username: str | None, fullname: str):
        assert self.pool
        async with self.pool.acquire() as con:
            await con.execute("""
            INSERT INTO subscribers(user_id, username, fullname, active)
            VALUES($1,$2,$3,TRUE)
            ON CONFLICT(user_id) DO UPDATE SET
              username=EXCLUDED.username,
              fullname=EXCLUDED.fullname,
              active=TRUE
            """, user_id, username, fullname)

    async def set_inactive(self, user_id: int):
        assert self.pool
        async with self.pool.acquire() as con:
            await con.execute("UPDATE subscribers SET active=FALSE WHERE user_id=$1", user_id)

    async def get_subscribers(self):
        assert self.pool
        async with self.pool.acquire() as con:
            return await con.fetch("""
              SELECT user_id, username, fullname
              FROM subscribers
              WHERE active=TRUE
              ORDER BY fullname
            """)

    async def create_broadcast(self, text: str, admin_chat_id: int, admin_message_id: int) -> int:
        assert self.pool
        async with self.pool.acquire() as con:
            row = await con.fetchrow("""
              INSERT INTO broadcasts(text, admin_chat_id, admin_message_id)
              VALUES($1,$2,$3)
              RETURNING id
            """, text, admin_chat_id, admin_message_id)
            return int(row["id"])

    async def set_delivery(self, broadcast_id: int, user_id: int, delivered: bool, error_text: str | None):
        assert self.pool
        async with self.pool.acquire() as con:
            await con.execute("""
            INSERT INTO delivery(broadcast_id, user_id, delivered, paid, error_text)
            VALUES($1,$2,$3,FALSE,$4)
            ON CONFLICT(broadcast_id, user_id) DO UPDATE SET
              delivered=EXCLUDED.delivered,
              error_text=EXCLUDED.error_text
            """, broadcast_id, user_id, delivered, error_text)

    async def mark_paid(self, broadcast_id: int, user_id: int):
        assert self.pool
        async with self.pool.acquire() as con:
            await con.execute("""
              UPDATE delivery
              SET paid=TRUE, paid_at=now()
              WHERE broadcast_id=$1 AND user_id=$2
            """, broadcast_id, user_id)

    async def get_admin_ref(self, broadcast_id: int):
        assert self.pool
        async with self.pool.acquire() as con:
            row = await con.fetchrow("""
              SELECT admin_chat_id, admin_message_id
              FROM broadcasts WHERE id=$1
            """, broadcast_id)
            return (int(row["admin_chat_id"]), int(row["admin_message_id"])) if row else None

    async def get_report_rows(self, broadcast_id: int):
        assert self.pool
        async with self.pool.acquire() as con:
            return await con.fetch("""
              SELECT s.user_id, s.username, s.fullname,
                     d.delivered, d.paid, d.error_text, d.paid_at
              FROM delivery d
              JOIN subscribers s ON s.user_id=d.user_id
              WHERE d.broadcast_id=$1
              ORDER BY s.fullname
            """, broadcast_id)
