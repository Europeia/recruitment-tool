from typing import List, Optional, Tuple

import aiomysql

from models import ChannelId, MessageId, ServerId

from .model import DatabaseConnection


class RecruitmentChannelRepository(DatabaseConnection):
    def __init__(self, pool: aiomysql.Pool):
        super().__init__(pool)

    async def get_all_recruitment_channels(self) -> List[Tuple[ServerId, ChannelId]]:
        result = await self._fetch_all("""SELECT serverId, channelId FROM recruitment_channels WHERE disabled = FALSE;""")

        return [(row[0], row[1]) for row in result]

    async def get_channel_whitelist(self, channel_id: ChannelId) -> List[str]:
        result = await self._fetch_all(
            """SELECT region
                    FROM exceptions
                        JOIN recruitment_channels ON recruitment_channels.id = exceptions.channelId
                    WHERE recruitment_channels.channelId = %s;
                """,
            (channel_id,),
        )

        return [row[0] for row in result]

    async def add_to_channel_whitelist(self, channel_id: ChannelId, region: str):
        await self._execute(
            """INSERT INTO exceptions (channelId, region) VALUES ((SELECT id FROM recruitment_channels WHERE channelId = %s), %s);""",
            (channel_id, region),
        )

    async def remove_from_channel_whitelist(self, channel_id: ChannelId, region: str):
        await self._execute(
            """DELETE FROM exceptions WHERE channelId = (SELECT id FROM recruitment_channels WHERE channelId = %s) AND region = %s;""",
            (channel_id, region),
        )

    async def get_global_whitelist(self) -> List[str]:
        result = await self._fetch_all("SELECT region FROM global_exceptions;")

        return [row[0] for row in result]

    async def add_to_global_whitelist(self, region: str):
        await self._execute("INSERT INTO global_exceptions (region) VALUES (%s);", (region,))

    async def remove_from_global_whitelist(self, region: str):
        await self._execute("DELETE FROM global_exceptions WHERE region = %s;", (region,))

    async def get_filters(self) -> List[str]:
        result = await self._fetch_all("SELECT pattern FROM filters;")

        return [row[0] for row in result]

    async def add_filter(self, pattern: str):
        await self._execute("INSERT INTO filters (pattern) VALUES (%s);", (pattern,))

    async def remove_filter(self, pattern: str):
        await self._execute("DELETE FROM filters WHERE pattern = %s;", (pattern,))

    async def is_registered(self, channel_id: ChannelId) -> bool:
        """check if a channel is registered for recruitment"""
        result = await self._fetch_one("""SELECT disabled FROM recruitment_channels WHERE channelId = %s;""", (channel_id,))

        if not result:
            return False

        return result[0]

    async def get_recruitment_message_id(self, channel_id: ChannelId) -> Optional[MessageId]:
        result = await self._fetch_one("""SELECT messageId FROM recruitment_channels WHERE channelId = %s;""", (channel_id,))

        if not result:
            return None

        return result[0]

    async def update_recruitment_message_id(self, channel_id: ChannelId, message_id: MessageId):
        await self._execute(
            """UPDATE recruitment_channels rc
                    JOIN recruitment_channels rc2
                        ON rc.id = rc2.id
                        SET rc.messageId = %s
                    WHERE rc2.channelId = %s;
                """,
            (message_id, channel_id),
        )

    async def register(self, server_id: ServerId, channel_id: ChannelId, message_id: MessageId):
        """register a channel for recruitment"""
        try:
            await self._execute(
                """INSERT INTO recruitment_channels (serverId, channelId, messageId) VALUES (%s, %s, %s);""",
                (server_id, channel_id, message_id),
            )
        except aiomysql.IntegrityError:
            # TODO: make into a custom exception
            raise Exception("Channel already registered")

    async def enable(self, channel_id: ChannelId) -> Optional[MessageId]:
        """reenable a previosly disabled recruitment channel and return its status embed message id, or None if not actively registered."""
        result = await self._fetch_one(
            """SELECT messageId FROM recruitment_channels WHERE channelId = %s AND disabled = TRUE;""", (channel_id,)
        )

        if not result:
            return None

        await self._execute("""UPDATE recruitment_channels SET disabled = FALSE WHERE channelId = %s;""", (channel_id,))

        return result[0]

    async def disable(self, channel_id: ChannelId) -> Optional[MessageId]:
        """disable a recruitment channel and return its status embed message id, or None if not actively registered."""
        result = await self._fetch_one(
            """SELECT messageId FROM recruitment_channels WHERE channelId = %s AND disabled = FALSE;""", (channel_id,)
        )

        if not result:
            return None

        await self._execute("""UPDATE recruitment_channels SET disabled = TRUE WHERE channelId = %s;""", (channel_id,))

        return result[0]

    async def add_region_to_whitelist(self, channel_id: ChannelId, region: str):
        await self._execute(
            """INSERT INTO exceptions (channelId, region) VALUES ((SELECT id FROM recruitment_channels WHERE channelId = %s), %s);""",
            (channel_id, region),
        )

    async def remove_region_from_whitelist(self, channel_id: ChannelId, region: str):
        await self._execute(
            """DELETE FROM exceptions WHERE channelId = (SELECT id FROM recruitment_channels WHERE channelId = %s) AND region = %s;""",
            (channel_id, region),
        )

    async def allow_server_registration(self, server_id: ServerId) -> bool:
        """check if a server is allowed to register recruitment channels"""
        result = await self._fetch_one("SELECT id FROM whitelist WHERE serverId = %s;", (server_id,))

        return result is not None
