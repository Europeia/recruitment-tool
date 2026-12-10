import asyncio
import io
import tempfile
from bisect import bisect_right
from collections import Counter
from datetime import date
from pathlib import Path

import discord
import jinja2
from discord import app_commands
from discord.ext import commands
from playwright.async_api import async_playwright

from components.bot import Bot
from components.errors import NotRegistered
from models import DiscordId

_BASE_PATH = Path(__file__).parent.parent.resolve()
_FONT_DIR = (_BASE_PATH / "fonts").resolve().as_uri()

_ENV = jinja2.Environment(loader=jinja2.FileSystemLoader(_BASE_PATH / "templates"), autoescape=jinja2.select_autoescape(["html", "j2"]))

_TEMPLATE = _ENV.get_template("2026-wrapped.html.j2")

_TITLES = {
    "The Spartan": "You recruited on more than three hundred days this year.",
    "Literally Sincluda": "You are literally the GROAT***.",
    "Cheat Day Enthusiast": "You started a lot of streaks this year, but you didn't keep them.",
    "Rising Star": "You sent more telegrams this year than last year.",
    "Lightweight": "You sent less than one telegram per day this year.",
    "One Hit Wonder": "You recruited on only a single day this year.",
    "The Artisan": "You had a low number of nations per recruitment batch.",
    "The Batchmaxxer": "You sent a lot of batches on each day you recruited.",
    "Hump Day Recruiter": "You sent most of your recruitment telegrams on Wednesday.",
    "Sunday Scaries Recruiter": "You sent most of your recruitment telegrams on Sunday.",
    "The Bandwagoner": "You haven't recruited this year. Did you register just for wrapped?",
}

_NUMERIC_TITLES = {
    "The Peerless": "You sent more than sixty thousand recruitment telegrams this year.",
    "The Godlike": "You sent more than forty thousand recruitment telegrams this year.",
    "The Ascendant": "You sent more than thirty thousand recruitment telegrams this year.",
    "The Exalted": "You sent more than twenty thousand recruitment telegrams this year.",
    "The Paragon": "You sent more than fifteen thousand recruitment telegrams this year.",
    "The Unrivaled": "You sent more than five thousand recruitment telegrams this year.",
    "The Distinguished": "You sent more than three thousand recruitment telegrams this year.",
    "The Noteworthy": "You sent more than two thousand recruitment telegrams this year.",
}

_DAYS_OF_THE_WEEK = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# zodiac start dates (per farmer's almanac) and names
_ZODIACS = [
    ((1, 20), "Aquarius"),
    ((2, 19), "Pisces"),
    ((3, 21), "Aries"),
    ((4, 20), "Taurus"),
    ((5, 21), "Gemini"),
    ((6, 21), "Cancer"),
    ((7, 23), "Leo"),
    ((8, 23), "Virgo"),
    ((9, 23), "Libra"),
    ((10, 23), "Scorpio"),
    ((11, 22), "Sagittarius"),
    ((12, 22), "Capricorn"),
]

_ZODIAC_STARTS = [start for start, _ in _ZODIACS]

_SINCLUDA_DISCORD_ID = DiscordId(860357098995187713)


class WrappedCog(commands.Cog):
    def __init__(self, bot: Bot):
        self._bot = bot
        self._playwright = None
        self._browser = None
        self._semaphore = asyncio.Semaphore(3)

    async def cog_load(self):
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch()

    async def cog_unload(self):
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    def _recruitment_by_day_of_week(self, by_day: dict[str, int]) -> Counter[str]:
        totals: Counter[str] = Counter()

        for day, count in by_day.items():
            totals[_DAYS_OF_THE_WEEK[date.fromisoformat(day).weekday()]] += count

        return totals

    def _top_day_of_week(self, by_day: dict[str, int]) -> str:
        return self._recruitment_by_day_of_week(by_day).most_common(1)[0][0]

    def _zodiac_sign(self, d: date) -> str:
        i = bisect_right(_ZODIAC_STARTS, (d.month, d.day)) - 1
        return _ZODIACS[i][1]

    def _recruitment_by_zodiac(self, by_day: dict[str, int]) -> Counter[str]:
        totals: Counter[str] = Counter()

        for day, count in by_day.items():
            totals[self._zodiac_sign(date.fromisoformat(day))] += count

        return totals

    def _top_zodiac(self, by_day: dict[str, int]) -> str:
        return self._recruitment_by_zodiac(by_day).most_common(1)[0][0]

    def _days_in_ytd(self) -> int:
        return (date.today() - date(2026, 1, 1)).days

    def _check_spartan_eligibility(self, recruitment_days: dict[str, int] | None) -> bool:
        if not recruitment_days:
            return False

        return len(recruitment_days) >= 300

    async def _check_sincluda_eligibility(self, user_id: int, recruitment_count: int | None) -> bool:
        if user_id == _SINCLUDA_DISCORD_ID:
            return True

        if not recruitment_count:
            return False

        # sincluda will do better than this
        if recruitment_count < 70_000:
            return False

        sincluda_recruitment_count = await self._bot.wrapped_repo.get_total_recruitment_count(_SINCLUDA_DISCORD_ID, 2026)

        if not sincluda_recruitment_count:
            return False

        return recruitment_count > sincluda_recruitment_count

    def _check_cheat_day_eligibility(self, streaks: list[int] | None) -> bool:
        if not streaks:
            return False

        sorted_streaks = sorted(streaks, reverse=True)

        print(sorted_streaks)

        return sorted_streaks[0] < 180 and sum(1 for i in streaks if i > 30) > 3

    async def _check_rising_star_eligibility(self, user_id: DiscordId, recruitment_count: int | None) -> bool:
        if not recruitment_count:
            return False

        last_year = await self._bot.wrapped_repo.get_total_recruitment_count(user_id, 2025)

        # this would technically mean that one performed better this year than last,
        # but it would also preclude all of our other fallthrough options
        if not last_year:
            return False

        # someone that sent this many telegrams is already a star <3
        if last_year > 1_000:
            return False

        return recruitment_count > last_year

    def _check_lightweight_eligibility(self, recruitment_count: int | None) -> bool:
        if not recruitment_count:
            return False

        return recruitment_count < self._days_in_ytd()

    def _check_one_hit_wonder_eligibility(self, recruitment_days: dict[str, int] | None) -> bool:
        if not recruitment_days:
            return False

        return len(recruitment_days) == 1

    def _check_artisan_eligibility(self, recruitment_count: int | None, batch_count: int | None) -> bool:
        if not recruitment_count or not batch_count:
            return False

        return recruitment_count / batch_count < 3.5

    def _check_batchmaxxer_eligibilty(self, recruitment_days: dict[str, int] | None, batch_count: int | None) -> bool:
        if not recruitment_days or not batch_count:
            return False

        return batch_count / len(recruitment_days) > 30

    def _check_hump_day_eligibility(self, recruitment_days: dict[str, int] | None) -> bool:
        if not recruitment_days:
            return False

        return self._top_day_of_week(recruitment_days) == "Wednesday"

    def _check_sunday_scaries_eligibility(self, recruitment_days: dict[str, int] | None) -> bool:
        if not recruitment_days:
            return False

        return self._top_day_of_week(recruitment_days) == "Sunday"

    def _check_numeric_award_eligibility(self, recruitment_count: int | None) -> bool:
        if not recruitment_count:
            return False

        return recruitment_count > 2000

    def _check_zodiac_eligibility(self, recruitment_days: dict[str, int] | None) -> bool:
        if not recruitment_days:
            return False

        return len(recruitment_days) > 0

    def _fmt_day(self, iso: str) -> str:
        d = date.fromisoformat(iso)

        return f"{d:%b} {d.day}"

    def _get_top_five_recruitment_days(self, recruitment_days: dict[str, int] | None) -> list[dict[str, str | int]]:
        if not recruitment_days:
            return []

        ranked = sorted(recruitment_days.items(), key=lambda kv: (-kv[1], kv[0]))[:5]

        return [{"date": self._fmt_day(iso), "count": count} for iso, count in ranked]

    def _get_numeric_title(self, recruitment_count: int) -> dict[str, str]:
        if recruitment_count > 60_000:
            return {"name": "The Peerless", "description": _NUMERIC_TITLES["The Peerless"]}
        elif recruitment_count > 40_000:
            return {"name": "The Godlike", "description": _NUMERIC_TITLES["The Godlike"]}
        elif recruitment_count > 30_000:
            return {"name": "The Ascendant", "description": _NUMERIC_TITLES["The Ascendant"]}
        elif recruitment_count > 20_000:
            return {"name": "The Exalted", "description": _NUMERIC_TITLES["The Exalted"]}
        elif recruitment_count > 15_000:
            return {"name": "The Paragon", "description": _NUMERIC_TITLES["The Paragon"]}
        elif recruitment_count > 5_000:
            return {"name": "The Unrivaled", "description": _NUMERIC_TITLES["The Unrivaled"]}
        elif recruitment_count > 3_000:
            return {"name": "The Distinguished", "description": _NUMERIC_TITLES["The Distinguished"]}
        else:
            return {"name": "The Noteworthy", "description": _NUMERIC_TITLES["The Noteworthy"]}

    async def _get_title(
        self,
        user_id: DiscordId,
        recruitment_count: int | None,
        recruitment_by_day: dict[str, int] | None,
        all_streaks: list[int] | None,
        batch_count: int | None,
    ) -> dict[str, str]:
        if await self._check_sincluda_eligibility(user_id, recruitment_count):
            return {"name": "Literally Sincluda", "description": _TITLES["Literally Sincluda"]}
        elif self._check_spartan_eligibility(recruitment_by_day):
            return {"name": "The Spartan", "description": _TITLES["The Spartan"]}
        elif self._check_cheat_day_eligibility(all_streaks):
            return {"name": "Cheat Day Enthusiast", "description": _TITLES["Cheat Day Enthusiast"]}
        elif await self._check_rising_star_eligibility(user_id, recruitment_count):
            return {"name": "Rising Star", "description": _TITLES["Rising Star"]}
        elif self._check_lightweight_eligibility(recruitment_count):
            return {"name": "Lightweight", "description": _TITLES["Lightweight"]}
        elif self._check_one_hit_wonder_eligibility(recruitment_by_day):
            return {"name": "One Hit Wonder", "description": _TITLES["One Hit Wonder"]}
        elif self._check_artisan_eligibility(recruitment_count, batch_count):
            return {"name": "The Artisan", "description": _TITLES["The Artisan"]}
        elif self._check_batchmaxxer_eligibilty(recruitment_by_day, batch_count):
            return {"name": "The Batchmaxxer", "description": _TITLES["The Batchmaxxer"]}
        elif self._check_hump_day_eligibility(recruitment_by_day):
            return {"name": "Hump Day Recruiter", "description": _TITLES["Hump Day Recruiter"]}
        elif self._check_sunday_scaries_eligibility(recruitment_by_day):
            return {"name": "Sunday Scaries Recruiter", "description": _TITLES["Sunday Scaries Recruiter"]}
        elif self._check_numeric_award_eligibility(recruitment_count):
            # the above check confirms that recruitment_count is a number greater
            # than 2,000
            assert isinstance(recruitment_count, int)

            return self._get_numeric_title(recruitment_count)
        elif self._check_zodiac_eligibility(recruitment_by_day):
            # the above check confirmes that recruitment_by_day is not None
            assert isinstance(recruitment_by_day, dict)

            return {
                "name": f"The {self._top_zodiac(recruitment_by_day)}",
                "description": "You did most of your recruitment under this star sign.",
            }
        else:
            return {"name": "The Bandwagoner", "description": _TITLES["The Bandwagoner"]}

    async def _render(self, stats: dict) -> bytes:
        if not self._browser:
            raise AttributeError("browser has not been started")

        async with self._semaphore:
            page = await self._browser.new_page(device_scale_factor=2)

            try:
                with tempfile.TemporaryDirectory() as tmp:
                    html = Path(tmp) / "card.html"
                    html.write_text(_TEMPLATE.render(font_dir=_FONT_DIR, **stats), encoding="utf-8")

                    # await page.goto(html.as_uri(), wait_until="networkidle")
                    await page.goto(html.as_uri())
                    # await page.wait_for_selector("#card")

                    await page.evaluate("document.fonts.ready")
                    return await page.locator("#card").screenshot(omit_background=True)
            finally:
                await page.close()

    @app_commands.command(name="wrapped", description="Your 2026 recruitment summary.")
    @app_commands.dm_only()
    async def wrapped(self, interaction: discord.Interaction):
        await interaction.response.defer(thinking=True)

        user_id = DiscordId(interaction.user.id)

        if not await self._bot.recruiter_repo.is_registered(user_id):
            raise NotRegistered(interaction.user)

        recruitment_count = await self._bot.wrapped_repo.get_total_recruitment_count(user_id, 2026)
        recruitment_days = await self._bot.wrapped_repo.get_recruitment_by_day(user_id, 2026)
        all_streaks = await self._bot.wrapped_repo.get_all_streaks(user_id, 2026)
        batch_count = await self._bot.wrapped_repo.get_total_batch_count(user_id, 2026)

        longest_streak = sorted(all_streaks, reverse=True)[0] if all_streaks and len(all_streaks) > 0 else None

        title = await self._get_title(user_id, recruitment_count, recruitment_days, all_streaks, batch_count)

        stats = {
            "avatar_url": interaction.user.display_avatar.replace(size=512, format="png").url,
            "name": interaction.user.display_name,
            "year": 2026,
            "telegrams": recruitment_count if recruitment_count else 0,
            "top_days": self._get_top_five_recruitment_days(recruitment_days),
            "longest_streak": longest_streak if longest_streak else 0,
            "archetype": title,
        }

        picture = await self._render(stats)
        file = discord.File(io.BytesIO(picture), filename="wrapped-2026.png")
        await interaction.followup.send(file=file)


async def setup(bot: Bot):
    await bot.add_cog(WrappedCog(bot))
