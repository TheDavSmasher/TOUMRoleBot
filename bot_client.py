import re
from dataclasses import dataclass

import discord
import configparser

from config_reader import write_to_storage, read_storage

REACT_ROLE_FORMAT = "React with {emoji} to this message to receive the {role} role."
REACT_ROLE_MATCH = re.compile(fr"^{REACT_ROLE_FORMAT.format(emoji=r"(.+)", role=r"<@&(\d+)>")}")

MESSAGE_URL_RE = r"https://discord.com/channels/(\d+)/(\d+)/(\d+)"

POLL_TRACK_FORMAT = "[POLL] Tracking session poll in {jump_url}:\n"
POLL_TRACK_MATCH = re.compile(fr"\[POLL] (?:T|(Finished t))racking session poll in {MESSAGE_URL_RE}(?:\.|:\s+)")

LOG_MESSAGE_MATCH = re.compile(r"\[(\w+)]\s+.+")


async def _get_poll_votes(poll: discord.Poll, role: discord.Role | None) -> tuple[set[int], set[int] | None]:
    user_ids: set[int] = set()
    role_user_ids: set[int] | None = set() if role else None

    for answer in poll.answers:
        async for user in answer.voters():
            user_ids.add(user.id)
            if role and role_user_ids is not None and role in user.roles:
                role_user_ids.add(user.id)

    return user_ids, role_user_ids


def _message_track_match(content: str) -> tuple[bool, tuple[int, int, int]] | None:
    track_match = POLL_TRACK_MATCH.match(content)
    if not track_match:
        return None

    return track_match.group(1), (int(track_match.group(2)), int(track_match.group(3)), int(track_match.group(4)))


def _valid_track_message(track_message: discord.Message | None, guild_id: int, channel_id: int, message_id: int) -> bool:
    if not track_message:
        return False

    track_match = _message_track_match(track_message.content)
    if (not track_match or
            track_match[0] or
            track_match[1][0] != guild_id or
            track_match[1][1] != channel_id or
            track_match[1][2] != message_id):
        return False

    return True


@dataclass
class PollVotes:
    user_ids: set[int]
    role_users: tuple[discord.Role, set[int]] | None
    track_message_id: int
    just_fetched: bool


class MongyClient(discord.Client):
    _loaded_guilds_data: configparser.ConfigParser | None = None

    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        intents.reactions = True
        intents.message_content = True
        intents.guild_scheduled_events = True
        intents.guild_polls = True

        mentions = discord.AllowedMentions(everyone=True)

        super().__init__(intents=intents, allowed_mentions=mentions)

    # region Guild Data

    @property
    def _guilds_data(self) -> configparser.ConfigParser:
        config = self._loaded_guilds_data
        if config is None:
            try:
                config = read_storage("guilds.ini")
            except configparser.ParsingError:
                config = configparser.ConfigParser()

                for guild in self.guilds:
                    config[f"Guild.{guild.id}"] = {
                        'log_channel_id': '-1',
                        'weekly_poll_channel_id': '-1',
                        'weekly_poll_role_id': '-1',
                        'react_roles_channel_id': '-1',
                        'test_channel_id': '-1',
                    }

                write_to_storage(config, "guilds.ini")

            self._loaded_guilds_data = config

        return config

    def weekly_poll_data(self, guild_id: int) -> tuple[int, int]:
        channel_id = self._guilds_data.getint(f"Guild.{guild_id}", 'weekly_poll_channel_id')
        role_id = self._guilds_data.getint(f"Guild.{guild_id}", 'weekly_poll_role_id')

        return channel_id, role_id

    def react_roles_channel_id(self, guild_id: int) -> int:
        return self._guilds_data.getint(f"Guild.{guild_id}", 'react_roles_channel_id')

    def _logging_channel_id(self, guild_id: int) -> int:
        return self._guilds_data.getint(f"Guild.{guild_id}", 'log_channel_id')

    def _test_channel_id(self, guild_id: int) -> int:
        return self._guilds_data.getint(f"Guild.{guild_id}", 'test_channel_id')

    # endregion

    # region React Role

    # (Channel ID, Message ID) -> (React Emoji, Role)
    _react_role_dict: dict[tuple[int, int], tuple[str, discord.Role]] = {}

    async def fetch_react_role(self, guild_id: int, channel_id: int, message_id: int) -> None | tuple[str, discord.Role]:
        if (channel_id, message_id) in self._react_role_dict:
            return self._react_role_dict[(channel_id, message_id)]

        message = await self.get_bot_message(guild_id, channel_id, message_id)

        if message is None or (match := REACT_ROLE_MATCH.match(message.content)) is None:
            return None

        await self._remove_message_cache(guild_id, channel_id, message_id)

        react_emoji = match.group(1)
        role_id = int(match.group(2))
        role = message.guild.get_role(role_id)

        self._react_role_dict[(channel_id, message_id)] = (react_emoji, role)
        return react_emoji, role

    async def register_react_role(self, channel: discord.abc.Messageable, emoji: str, role: discord.Role, desc: str | None = None):
        content = REACT_ROLE_FORMAT.format(emoji=emoji, role=role.mention)
        if desc is not None:
            content += "\n\n" + desc

        message: discord.Message | None = None
        try:
            message = await channel.send(content=content)
            await message.add_reaction(emoji)
        except discord.HTTPException as e:
            if message:
                await message.delete()
            raise e

        self._react_role_dict[(message.channel.id, message.id)] = (emoji, role)

    # endregion

    # region Cache

    # Guild ID -> Guild
    _guild_cache: dict[int, discord.Guild | None] = {}

    def get_guild(self, guild_id: int, /) -> discord.Guild | None:
        if guild_id not in self._guild_cache:
            self._guild_cache[guild_id] = super().get_guild(guild_id)

        return self._guild_cache.get(guild_id)

    # (Guild ID, User ID) -> Member
    _member_cache: dict[tuple[int, int], discord.Member | None] = {}

    def get_guild_member(self, guild_id: int, user_id: int, /) -> discord.Member | None:
        if user_id == self.user.id:
            return None

        key = (guild_id, user_id)
        if key not in self._member_cache:
            if (guild := self.get_guild(guild_id)) is not None:
                member = guild.get_member(user_id)
                if member is not None and not member.bot:
                    self._member_cache[key] = member

        return self._member_cache.get(key)

    # (Guild ID, Channel ID) -> Channel
    _channel_cache: dict[tuple[int, int], discord.abc.Messageable | None] = {}

    def get_guild_channel(self, guild_id: int, channel_id: int, /) -> discord.abc.Messageable | None:
        key = (guild_id, channel_id)
        if key not in self._channel_cache:
            if (guild := self.get_guild(guild_id)) is not None:
                self._channel_cache[key] = guild.get_channel(channel_id)

        return self._channel_cache.get(key)

    # (Guild ID, Channel ID, Message ID) -> Message
    _message_cache: dict[tuple[int, int, int], discord.Message | None] = {}

    async def get_bot_message(self, guild_id: int, channel_id: int, message_id: int, /) -> discord.Message | None:
        key = (guild_id, channel_id, message_id)
        if key not in self._message_cache:
            if (channel := self.get_guild_channel(*key[:2])) is not None:
                message = await channel.fetch_message(message_id)
                if message is not None and message.author == self.user:
                    log_match = LOG_MESSAGE_MATCH.match(message.content)
                    poll_match = _message_track_match(message.content)
                    if (log_match is None or log_match.group(1) not in ("INFO", "ERROR") or
                            (poll_match is not None and not poll_match[0] and await self.get_bot_message(*(poll_match[1])))):
                        self._message_cache[key] = message

        return self._message_cache.get(key)

    def _cache_sent_message(self, message: discord.Message):
        self._message_cache[(message.guild.id, message.channel.id, message.id)] = message

    async def _remove_message_cache(self, guild_id: int, channel_id: int, message_id: int, delete: bool = True):
        key = (guild_id, channel_id, message_id)

        message = self._message_cache.pop(key, None)
        self._react_role_dict.pop((channel_id, message_id), None)

        log_channel_id = self._logging_channel_id(guild_id)
        # If removing tracked poll,
        poll_votes = self._poll_votes.pop(key, None)
        if poll_votes:
            # Remove its track log
            track_message = self._message_cache.pop((guild_id, log_channel_id, poll_votes.track_message_id), None)
            if track_message and delete:
                await track_message.delete()
            return

        # If removing track log,
        if (message and channel_id == log_channel_id and
                (poll_match := _message_track_match(message.content)) is not None):
            # Remove its poll tracking
            self._message_cache.pop(poll_match[1], None)

    # endregion

    # region Poll Tracking

    # (Guild ID, Channel ID, Message ID) -> PollVotes
    _poll_votes: dict[tuple[int, int, int], PollVotes] = {}

    async def track_poll(self, message: discord.Message, role: discord.Role | None = None):
        guild_id = message.guild.id
        log_channel = self.get_guild_channel(guild_id, self._logging_channel_id(guild_id))
        if not log_channel:
            return

        self._cache_sent_message(message)

        user_ids: set[int] = set()
        role_users: tuple[discord.Role, set[int]] | None = None
        if role:
            role_users = (role, set())

        track_log = self._get_poll_track_log(message, user_ids, role_users)
        track_message = await log_channel.send(
            content=track_log,
            allowed_mentions=discord.AllowedMentions(users=False)
        )
        self._cache_sent_message(track_message)

        self._poll_votes[(message.guild.id, message.channel.id, message.id)] = PollVotes(user_ids, role_users, track_message.id, False)

    async def get_tracked_poll(self, guild_id: int, channel_id: int, message_id: int) -> PollVotes | None:
        key = (guild_id, channel_id, message_id)
        if key not in self._poll_votes:
            message = await self.get_bot_message(*key)
            if message is not None and message.poll:
                track_message = await self._get_poll_track_message(None, *key)
                if track_message is not None:
                    role = message.role_mentions[0] if message.role_mentions else None
                    user_ids, role_user_ids = await _get_poll_votes(message.poll, role)
                    role_users = (role, role_user_ids) if role else None

                    self._poll_votes[key] = PollVotes(user_ids, role_users, track_message.id, True)
        else:
            votes = self._poll_votes[key]
            if votes.just_fetched:
                votes.just_fetched = False

        return self._poll_votes.get(key)

    async def try_update_poll_track(self, payload: discord.RawReactionActionEvent) -> bool:
        guild_id, log_channel_id, track_id = payload.guild_id, payload.channel_id, payload.message_id

        track_message = await self.get_bot_message(guild_id, log_channel_id, track_id)
        if not track_message:
            return False

        track_match = _message_track_match(track_message.content)
        if not track_match:
            return False

        finished, poll_match = track_match
        if finished:
            return False

        self._poll_votes.pop(poll_match, None)
        poll_votes = await self.get_tracked_poll(*poll_match)
        if not poll_votes:
            return False

        await self._update_poll_track_log_finish(poll_match, poll_votes, False)
        await track_message.remove_reaction(payload.emoji, payload.member)

        return True

    async def _update_poll_track_log_finish(self, key: tuple[int, int, int], votes: PollVotes, is_finalized: bool):
        guild_id, channel_id, message_id = key
        await self._update_poll_track_log(guild_id, channel_id, message_id, votes, True if is_finalized else None)

    async def _update_poll_track_log(self, guild_id: int, channel_id: int, message_id: int, votes: PollVotes, is_finalized: bool | None = False):
        track_message = await self._get_poll_track_message(votes.track_message_id, guild_id, channel_id, message_id)
        if not track_message:
            return

        message = await self.get_bot_message(guild_id, channel_id, message_id)
        if not message:
            return

        if is_finalized or (is_finalized is None and message.poll.is_finalized()):
            track_log = f"[POLL] Finished tracking session poll in {message.jump_url}."
        else:
            track_log = self._get_poll_track_log(message, votes.user_ids, votes.role_users)

        await track_message.edit(
            content=track_log,
            allowed_mentions=discord.AllowedMentions(users=False)
        )

    async def _get_poll_track_message(self, track_id: int | None, guild_id: int, channel_id: int, message_id: int) -> discord.Message | None:
        log_channel_id = self._logging_channel_id(guild_id)

        if track_id is not None:
            track_message = await self.get_bot_message(guild_id, log_channel_id, track_id)

            if _valid_track_message(track_message, guild_id, channel_id, message_id):
                return track_message
            return None

        log_channel = self.get_guild_channel(guild_id, log_channel_id)
        if not log_channel:
            return None

        async for message in log_channel.history():
            if _valid_track_message(message, guild_id, channel_id, message_id):
                return message

        return None

    def _get_poll_track_log(self, message: discord.Message, user_ids: set[int], role_users: tuple[discord.Role, set[int]] | None) -> str:
        log_content = POLL_TRACK_FORMAT.format(jump_url=message.jump_url)

        total_members, missing_members = self._get_member_count(user_ids, message.channel.members)
        log_content += f"\n**Votes:** {len(user_ids)}/{total_members}"

        role_missing_members: list[discord.Member] = []
        if role_users:
            role, role_user_ids = role_users

            total_role_members, role_missing_members = self._get_member_count(role_user_ids, role.members)
            log_content += f" ({len(role_user_ids)}/{total_role_members})"

            missing_members = [m for m in missing_members if m not in role_missing_members]

        if missing_members or role_missing_members:
            log_content += "\n\nMissing votes:\n"
            if missing_members:
                log_content += ", ".join(m.mention for m in missing_members)
            if role_missing_members:
                log_content += " (" + ", ".join(m.mention for m in role_missing_members) + ")"

        return log_content

    def _get_member_count(self, user_ids: set[int], members: list[discord.Member]) -> tuple[int, list[discord.Member]]:
        total = len(members)
        if self.user in members:
            total = total - 1

        return total, [member for member in members if member.id not in user_ids and member != self.user]

    # endregion

    # region Events

    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent):
        key = (payload.guild_id, payload.channel_id, payload.message_id)
        if key not in self._message_cache:
            return

        if await self._on_poll_end(payload):
            return

        channel = self.get_guild_channel(*key[:2])
        self._message_cache[key] = await channel.fetch_message(payload.message_id)

    async def _on_poll_end(self, payload: discord.RawMessageUpdateEvent) -> bool:
        key = (payload.guild_id, payload.channel_id, payload.message_id)

        poll_votes = await self.get_tracked_poll(*key)
        if not poll_votes:
            return False

        poll_data = payload.data.get("poll")
        if not poll_data:
            return False

        results = poll_data.get("results", {})
        if not results.get("is_finalized"):
            return False

        await self._update_poll_track_log_finish(key, poll_votes, True)

        await self._remove_message_cache(*key, False)
        return True

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        guild_id, channel_id, message_id = payload.guild_id, payload.channel_id, payload.message_id
        await self._remove_message_cache(guild_id, channel_id, message_id)

    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent):
        guild_id, channel_id = payload.guild_id, payload.channel_id
        for message_id in payload.message_ids:
            await self._remove_message_cache(guild_id, channel_id, message_id)

    async def on_raw_poll_vote_add(self, payload: discord.RawPollVoteActionEvent):
        guild_id, channel_id, message_id, user_id = payload.guild_id, payload.channel_id, payload.message_id, payload.user_id

        poll_votes = await self.get_tracked_poll(guild_id, channel_id, message_id)
        if not poll_votes:
            return

        user_ids, role_users = poll_votes.user_ids, poll_votes.role_users

        if not poll_votes.just_fetched and user_id in user_ids:
            return

        member = self.get_guild_member(guild_id, user_id)
        if not member:
            return

        if role_users:
            role, role_user_ids = role_users
            if role and role in member.roles:
                role_user_ids.add(user_id)

        user_ids.add(user_id)

        await self._update_poll_track_log(guild_id, channel_id, message_id, poll_votes)

    async def on_raw_poll_vote_remove(self, payload: discord.RawPollVoteActionEvent):
        guild_id, channel_id, message_id, user_id = payload.guild_id, payload.channel_id, payload.message_id, payload.user_id

        poll_votes = await self.get_tracked_poll(guild_id, channel_id, message_id)
        if not poll_votes:
            return

        user_ids, role_users, = poll_votes.user_ids, poll_votes.role_users

        if not poll_votes.just_fetched and user_id not in user_ids:
            return

        if role_users:
            role_users[1].discard(user_id)

        user_ids.discard(user_id)

        await self._update_poll_track_log(guild_id, channel_id, message_id, poll_votes)

    # endregion

    # region Logging

    async def info(self, guild_id: int, content: str):
        await self._log_level(guild_id, content, "INFO")

    async def error(self, guild_id: int, content: str):
        await self._log_level(guild_id, content, "ERROR")

    async def _log_level(self, guild_id: int, content: str, level: str):
        channel = self.get_guild_channel(guild_id, self._logging_channel_id(guild_id))
        if not channel:
            return

        await channel.send(f"[{level}] {content}", allowed_mentions=discord.AllowedMentions.none())

    # endregion
