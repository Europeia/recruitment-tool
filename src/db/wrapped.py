from datetime import datetime

import aiomysql

from models import DiscordId

from .model import DatabaseConnection


class WrappedRepository(DatabaseConnection):
    def __init__(self, pool: aiomysql.Pool):
        super().__init__(pool)

    @staticmethod
    def _date_bounds(year: int) -> tuple[datetime, datetime]:
        return datetime(year, 1, 1), datetime(year + 1, 1, 1)

    async def get_total_recruitment_days(self, user_id: DiscordId, year: int) -> int | None:
        """number of days the given user recruited on during the year"""
        row = await self._fetch_one(
            """SELECT COUNT(DISTINCT DATE(telegrams.timestamp))
               FROM telegrams
                        JOIN users ON users.id = telegrams.recruiterId
               WHERE users.discordId = %s
                 AND telegrams.timestamp >= %s
                 AND telegrams.timestamp < %s;""",
            (user_id, *self._date_bounds(year)),
        )

        return row[0] or None if row else None

    async def get_total_recruitment_count(self, user_id: DiscordId, year: int) -> int | None:
        """total nations telegrammed during the year"""
        row = await self._fetch_one(
            """SELECT SUM(telegrams.nationCount)
               FROM telegrams
                        JOIN users ON users.id = telegrams.recruiterId
               WHERE users.discordId = %s
                 AND telegrams.timestamp >= %s
                 AND telegrams.timestamp < %s;""",
            (user_id, *self._date_bounds(year)),
        )

        return int(row[0]) if row and row[0] is not None else None

    async def get_all_streaks(self, user_id: int, year: int) -> list[int] | None:
        """
        lengths in days of every 2+ day recruitment streak that occurred
        partially or fully within `year`. if this method returns None but the
        user has recruited, you can assume that their longest "streak" is 1 day
        """
        rows = await self._fetch_all(
            """WITH daily AS (SELECT DISTINCT DATE(telegrams.timestamp) AS dt
                            FROM telegrams
                                    JOIN users ON users.id = telegrams.recruiterId
                            WHERE users.discordId = %s),
                    islands AS (SELECT dt,
                                    DATE_SUB(dt, INTERVAL ROW_NUMBER() OVER (ORDER BY dt) DAY) AS island
                                FROM daily)
            SELECT COUNT(*) AS streak_days
            FROM islands
            GROUP BY island
            HAVING streak_days >= 3
                AND MAX(dt) >= %s
                AND MIN(dt) < %s
            ORDER BY MIN(dt);""",
            (user_id, *self._date_bounds(year)),
        )

        return [row[0] for row in rows] or None

    async def get_recruitment_by_day(self, user_id: DiscordId, year: int) -> dict[str, int] | None:
        """nations telegrammed per day, keyed by date for days with any activity"""
        rows = await self._fetch_all(
            """SELECT DATE(telegrams.timestamp) AS dt, SUM(telegrams.nationCount)
               FROM telegrams
                        JOIN users ON users.id = telegrams.recruiterId
               WHERE users.discordId = %s
                 AND telegrams.timestamp >= %s
                 AND telegrams.timestamp < %s
               GROUP BY dt
               ORDER BY dt;""",
            (user_id, *self._date_bounds(year)),
        )

        return {dt.isoformat(): int(count) for dt, count in rows} or None

    async def get_total_batch_count(self, user_id: DiscordId, year: int) -> int | None:
        """umber of recruitment batches the user sent during the year"""
        row = await self._fetch_one(
            """SELECT COUNT(*)
            FROM telegrams
                        JOIN users ON users.id = telegrams.recruiterId
            WHERE users.discordId = %s
                AND telegrams.timestamp >= %s
                AND telegrams.timestamp < %s;""",
            (user_id, *self._date_bounds(year)),
        )

        return row[0] or None if row else None
