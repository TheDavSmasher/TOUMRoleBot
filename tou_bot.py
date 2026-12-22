import os
import datetime
import pathlib

import discord
from discord import app_commands
from discord.ext import tasks

from bot_client import MongyClient
from config_reader import load_roles_preset, guild_preset_path, DEFAULT_PRESET_PATH
from emoji_transformer import EmojiTransformer
from role_types import AlignData
from tou_bot_layout import MongyLayout, set_active_preset, get_role_list, get_roles_preset, RoleLayout


client = MongyClient()
tree = app_commands.CommandTree(client)


async def _send_new_poll(guild_id: int, ping: bool = True):
    poll = discord.Poll(
        question="Days for Session",
        duration=datetime.timedelta(days=3),
        multiple=True
    )

    poll.add_answer(text="Monday")
    poll.add_answer(text="Tuesday")
    poll.add_answer(text="Wednesday")
    poll.add_answer(text="Thursday")
    poll.add_answer(text="Friday")
    poll.add_answer(text="Saturday")
    poll.add_answer(text="Unsure")
    poll.add_answer(text="Not this week")

    channel_id, role_id = client.weekly_poll_data(guild_id)

    channel = client.get_guild_channel(guild_id, channel_id)
    if not channel:
        return

    role = None
    if ping:
        role = client.get_guild(guild_id).get_role(role_id)

    message = await channel.send(
        content=role.mention if role else None,
        poll=poll,
        allowed_mentions=discord.AllowedMentions(roles=True)
    )

    await client.track_poll(message, role)


# region Commands

# region Role Commands

@tree.command(name="active_roles", description="View the currently active roles.")
async def active_roles(interaction: discord.Interaction):
    await interaction.response.send_message(
        view=MongyLayout(interaction.guild_id, True),
        ephemeral=True
    )


@tree.command(name="all_roles", description="View all roles in the mod.")
async def all_roles(interaction: discord.Interaction):
    await interaction.response.send_message(
        view=MongyLayout(interaction.guild_id, False),
        ephemeral=True
    )


async def find_role_autocomplete(_: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    role_list = [role for role in get_role_list() if current.lower() in role[0].lower()]
    return [app_commands.Choice(name=name, value=f"{name}:{align}") for name, align in sorted(role_list)[:25]]


@tree.command(name="find_role", description="Find a role by its name.")
@app_commands.autocomplete(role=find_role_autocomplete)
async def find_role(interaction: discord.Interaction, role: str):
    name, align = role.split(':')
    await interaction.response.send_message(
        view=RoleLayout(AlignData.from_str(align), name, None).load(),
        ephemeral=True
    )

# endregion


# region Role Presets

@tree.command(name="add_role_preset", description="Add a preset of active roles.")
@app_commands.describe(config_file="Config file")
async def add_role_preset(interaction: discord.Interaction, config_file: discord.Attachment, fail_on_exists: bool = False, set_active: bool = False):
    await interaction.response.defer(
        ephemeral=True
    )

    preset = pathlib.Path(config_file.filename).stem
    preset_path = guild_preset_path(interaction.guild_id, create_folder=True, preset=preset)
    edit_preset = preset_path.exists()

    config_byes = await config_file.read()
    if "Roles" not in load_roles_preset(config_byes):
        raise app_commands.AppCommandError("File does not contain role data.")

    if edit_preset and fail_on_exists:
        raise app_commands.AppCommandError(f"Role preset {preset} already exists.")

    await config_file.save(preset_path)
    if edit_preset:
        response = f"Existing preset {preset} edited successfully"
    else:
        response = f"Role preset {preset} added successfully"

    if set_active:
        set_active_preset(interaction.guild_id, preset)
        response += " and set as active."
    else:
        response += "."

    await interaction.followup.send(
        response,
        ephemeral=True
    )


async def _saved_presets_autocomplete(interaction: discord.Interaction, current: str | None) -> list[app_commands.Choice[str]]:
    saved_presets = [f.stem for f in guild_preset_path(interaction.guild_id).iterdir()
                     if f.is_file() and not current or current.lower() in f.stem.lower()]
    return [app_commands.Choice(name=preset, value=preset) for preset in sorted(saved_presets)[:25]]


@tree.command(name="change_active_preset", description="Change the active preset.")
@app_commands.describe(preset="The preset to set as active.")
@app_commands.autocomplete(preset=_saved_presets_autocomplete)
async def change_active_preset(interaction: discord.Interaction, preset: str | None):
    await interaction.response.defer(
        ephemeral=True
    )

    set_active_preset(interaction.guild_id, preset)

    await interaction.followup.send(
        f"Changed active preset to {preset}",
        ephemeral=True
    )


@add_role_preset.error
@change_active_preset.error
async def load_preset_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    await interaction.followup.send(
        f"An error occurred while loading preset: {error}",
        ephemeral=True
    )


@tree.command(name="get_preset", description="Get the active preset, or preset by name.")
@app_commands.describe(preset="The preset to get.")
@app_commands.autocomplete(preset=_saved_presets_autocomplete)
async def get_preset(interaction: discord.Interaction, preset: str | None = None):
    guild_id = interaction.guild.id

    if preset:
        preset_name = preset
        preset_path = guild_preset_path(guild_id, preset=preset)
    else:
        active_preset_name, _ = get_roles_preset(guild_id)

        if active_preset_name:
            preset_name = active_preset_name
            preset_path = guild_preset_path(guild_id, preset=active_preset_name)
        else:
            preset_name = "Default"
            preset_path = DEFAULT_PRESET_PATH

    if not preset_path.exists():
        raise app_commands.AppCommandError(f"Role preset {preset} does not exist.")

    await interaction.response.send_message(
        f"{"Got active" if not preset else "Found"} preset: {preset_name}",
        file=discord.File(preset_path)
    )


@get_preset.error
async def get_preset_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    await interaction.response.send_message(
        f"Could not get preset: {error}",
        ephemeral=True
    )


@tree.command(name="remove_role_preset", description="Remove a preset of active roles.")
@app_commands.describe(preset="The preset to remove.")
@app_commands.autocomplete(preset=_saved_presets_autocomplete)
async def remove_role_preset(interaction: discord.Interaction, preset: str):
    path = guild_preset_path(interaction.guild_id, preset=preset)

    if not path.exists():
        raise app_commands.AppCommandError(f"Role preset {preset} does not exist.")

    path.unlink()
    await interaction.response.send_message(
        f"Removed role preset {preset}",
        ephemeral=True
    )


@remove_role_preset.error
async def remove_role_preset_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    await interaction.response.send_message(
        f"Could not remove role preset: {error}",
        ephemeral=True
    )

# endregion


@tree.command(name="session_poll", description="Create a poll for session attendance.")
@app_commands.describe(ping="Ping @Mongy Regular")
async def host_session_poll(interaction: discord.Interaction, ping: bool):
    await _send_new_poll(interaction.guild_id, ping)


@tree.command(name="register_react_role", description="Register an message with an emoji reaction to give out a role in the server.")
@app_commands.describe(role="The role to give to the user.", react_emoji="The emoji the message will expect in a reaction.", desc="Describe what the role does.")
async def register_react_role(
    interaction: discord.Interaction,
    role: discord.Role,
    react_emoji: app_commands.Transform[discord.PartialEmoji | str, EmojiTransformer],
    desc: str | None = None
):
    channel = client.get_guild_channel(interaction.guild_id, client.react_roles_channel_id(interaction.guild_id))
    if not channel:
        raise app_commands.AppCommandError("Could not find a react role channel.")

    await client.register_react_role(channel, str(react_emoji), role, desc)

    await client.info(interaction.guild_id, f"Registered emoji {react_emoji} and role {role.mention} successfully")


@register_react_role.error
async def register_react_role_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    await client.error(interaction.guild_id, f"An error occurred while registering an emoji role: {error}")

# endregion


# region Loops

timezone = datetime.datetime.now().astimezone().tzinfo


@tasks.loop(time=datetime.time(hour=14, tzinfo=timezone))
async def weekly_poll():
    if datetime.datetime.now(timezone).weekday() != 6:
        return

    for guild in client.guilds:
        await _send_new_poll(guild.id)


@weekly_poll.before_loop
async def before_poll():
    await client.wait_until_ready()

# endregion


# region Client Events

@client.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    if await client.try_update_poll_track(payload):
        return

    guild_id, channel_id, message_id, user_id = payload.guild_id, payload.channel_id, payload.message_id, payload.user_id

    member = client.get_guild_member(guild_id, user_id)
    if not member:
        return

    react_role = await client.fetch_react_role(guild_id, channel_id, message_id)
    if not react_role:
        return

    react_emoji, role = react_role
    if str(payload.emoji) != react_emoji:
        return

    await member.add_roles(role)

    await client.info(guild_id, f"Added {role.mention} role to {member.mention}.")


@client.event
async def on_raw_reaction_remove(payload: discord.RawReactionActionEvent):
    guild_id, channel_id, message_id, user_id = payload.guild_id, payload.channel_id, payload.message_id, payload.user_id

    member = client.get_guild_member(guild_id, user_id)
    if not member:
        return

    react_role = await client.fetch_react_role(guild_id, channel_id, message_id)
    if not react_role:
        return

    react_emoji, role = react_role
    if str(payload.emoji) != react_emoji:
        return

    await member.remove_roles(role)

    await client.info(guild_id, f"Removed {role.mention} role from {member.mention}.")


@client.event
async def on_ready():
    await tree.sync()

    if not weekly_poll.is_running():
        weekly_poll.start()

# endregion


if __name__ == "__main__":
    token = os.getenv('TOKEN')
    client.run(token)
