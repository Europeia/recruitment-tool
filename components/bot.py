import logging
from datetime import datetime, timezone

import aiomysql
import discord
from discord.ext import commands

from components.errors import LastRecruitmentTooRecent, NationNotFound, NotRegistered
from components.ns_client import NSClient
from components.queue import QueueManager
from components.session import SessionManager
from models import ChannelId, DiscordId
from src.db import RecruiterRepository, RecruitmentChannelRepository, ReportRepository, WrappedRepository

logger = logging.getLogger("main")


class Bot(commands.Bot):
    @property
    def recruiter_repo(self) -> RecruiterRepository:
        return self._recruiter_repo

    @property
    def recruitment_channel_repo(self) -> RecruitmentChannelRepository:
        return self._recruitment_channel_repo

    @property
    def report_repo(self) -> ReportRepository:
        return self._report_repo

    @property
    def wrapped_repo(self) -> WrappedRepository:
        return self._wrapped_repo

    @property
    def ns(self) -> NSClient:
        return self._ns

    @property
    def queue_manager(self) -> QueueManager:
        """The recruitment queue"""
        return self._queue_list

    @property
    def session_manager(self) -> SessionManager:
        return self._session_manager

    def __init__(self, ns: NSClient, ql: QueueManager, pool: aiomysql.Pool):
        import cogs.recruit

        intents = discord.Intents.default()

        super().__init__(command_prefix="!", intents=intents)

        self._recruiter_repo = RecruiterRepository(pool)
        self._recruitment_channel_repo = RecruitmentChannelRepository(pool)
        self._report_repo = ReportRepository(pool)
        self._wrapped_repo = WrappedRepository(pool)
        self._ns = ns
        self._queue_list = ql
        self._session_manager = SessionManager()
        self._recruit_view = cogs.recruit.RecruitView(self)

    async def setup_hook(self):
        self.add_view(self._recruit_view)

        default_cogs = ["base", "recruit", "report", "error_handler", "session", "wrapped"]

        logger.info("loading cogs")
        for cog in default_cogs:
            await self.load_extension(f"cogs.{cog}")
            logger.debug("loaded cog: %s", cog)

    async def add_or_update_recruiter(
        self, user: discord.User | discord.Member, nation: str, template: str, session_length: int, channel_id: ChannelId
    ):
        try:
            founded_time = datetime.fromtimestamp(int((await self._ns.get(nation=nation, q="foundedtime")).find("FOUNDEDTIME").text))
        except AttributeError, ValueError:
            raise NationNotFound(user, nation)

        discord_id = DiscordId(user.id)

        recruiter_id = await self._recruiter_repo.get_recruiter_id(discord_id, channel_id)

        if recruiter_id:
            await self._recruiter_repo.update_recruiter(recruiter_id, nation, template, session_length, founded_time)
        else:
            await self._recruiter_repo.add_recruiter(discord_id, nation, template, session_length, founded_time, channel_id)

    async def get_recruiter(self, user: discord.User | discord.Member, channel_id: ChannelId):
        discord_id = DiscordId(user.id)

        recruiter = await self._recruiter_repo.get_recruiter(discord_id, channel_id)

        if not recruiter:
            raise NotRegistered(user)

        return recruiter

    async def create_recruitment_response(self, user: discord.User | discord.Member, channel_id: ChannelId):
        from cogs.recruit import TelegramView

        discord_id = DiscordId(user.id)

        session = self._session_manager.get_session_by_id(discord_id)
        if session is not None:
            recruiter = session.recruiter
        else:
            recruiter = await self.get_recruiter(user, channel_id)

        current_time = datetime.now(timezone.utc)
        next_recruitment_at = recruiter.next_recruitment_at()

        if next_recruitment_at and next_recruitment_at >= current_time:
            reset_in = (next_recruitment_at - current_time).total_seconds()
            raise LastRecruitmentTooRecent(user, reset_in)

        nations = self._queue_list.get_nations(channel_id)
        cooldown = recruiter.get_cooldown(len(nations))

        if session is not None:
            session.last_activity = current_time
        recruiter.record_recruitment(current_time, len(nations))
        await self._recruiter_repo.record_recruitment(current_time, recruiter, len(nations))

        embed = discord.Embed(title="Recruit", color=int("2d0001", 16))
        embed.add_field(name="Nations", value="\n".join([f"https://www.nationstates.net/nation={nation}" for nation in nations]))
        embed.add_field(name="Template", value=f"```{recruiter.template}```", inline=False)
        embed.set_footer(text=f"Initiated by {recruiter.nation} at {datetime.now(timezone.utc).strftime('%H:%M:%S')}")

        view = TelegramView(cooldown=cooldown)
        view.add_item(
            discord.ui.Button(
                label="Open Telegram",
                style=discord.ButtonStyle.link,
                url=f"https://nationstates.net/page=compose_telegram?tgto={','.join(nations)}&message=%25{recruiter.template}%25&generated_by=Asperta+Recruitment+Bot",
            )
        )

        return embed, view, cooldown

    async def resolve_channel(self, channel_id: ChannelId) -> discord.TextChannel | discord.Thread | None:
        channel = self.get_channel(channel_id)

        if channel:
            if not isinstance(channel, (discord.TextChannel, discord.Thread)):
                logger.warning("unexpected type for channel %d: %s", channel_id, type(channel))
                return None

            return channel

        try:
            channel = await self.fetch_channel(channel_id)
        except Exception:
            logger.warning("unable to retrieve channel %d", channel_id)
        else:
            if not isinstance(channel, (discord.TextChannel, discord.Thread)):
                logger.warning("unexpected type for channel %d: %s", channel_id, type(channel))
                return None

            return channel

        return None

    async def resolve_user(self, user_id: DiscordId) -> discord.User | None:
        user = self.get_user(user_id)

        if user:
            return user

        user = await self.fetch_user(user_id)

        if user:
            return user

        return None

    async def update_status_embed(self, channel_id: ChannelId):
        logger.debug("updating status embed for channel %d", channel_id)

        embed = discord.Embed(title="Recruitment Queue")
        embed.add_field(name="Nations in Queue", value=self._queue_list.get_nation_count(channel_id))
        embed.add_field(name="Last Updated", value=f"<t:{int(self._queue_list.channel(channel_id).last_updated.timestamp())}:R>")

        sessions = self._session_manager.get_sessions_by_channel_id(channel_id)

        match l := len(sessions):
            case _ if l > 5:
                formatted_sessions = ("\n".join(f"<@{session.recruiter_id}>" for session in sessions[:5])) + "\n..."
            case _ if l > 0:
                formatted_sessions = "\n".join(f"<@{session.recruiter_id}>" for session in sessions)
            case _:
                formatted_sessions = "None"

        embed.add_field(name="Active Sessions", value=formatted_sessions, inline=False)

        message_id = await self._recruitment_channel_repo.get_recruitment_message_id(channel_id)

        if message_id is None:
            logger.warning("no active recruitment channel row for channel %d", channel_id)
            return

        channel = await self.resolve_channel(channel_id)

        if not channel:
            logger.warning("unable to resolve channel %d", channel_id)
            return

        try:
            message = await channel.fetch_message(message_id)
        except discord.NotFound:
            logger.warning("message: %d not found, skipping", message_id)
            return
        except Exception as e:
            logger.warning("unspecified error while retrieving message %d: %s", message_id, e)
            return

        try:
            await message.edit(embed=embed, view=self._recruit_view)
        except discord.HTTPException as e:
            logger.warning("Failed to edit message %d in channel %d: %s", message_id, channel_id, e)

    async def update_status_embeds(self):
        logger.info("updating all status embeds")
        self.queue_manager.prune()

        channels = await self._recruitment_channel_repo.get_all_recruitment_channels()

        for _, channel_id in channels:
            try:
                await self.update_status_embed(channel_id)
            except Exception as e:
                logger.error("Failed to update status embed for channel %d: %s", channel_id, e)
