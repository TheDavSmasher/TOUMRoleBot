import configparser
import math

import discord
from discord.ui import *
from discord import SelectOption

from config_reader import load_roles_preset, active_config_roles
from role_types import TeamCatRoles, RoleTeam, RoleDesc, AlignData, RoleAlignment
from wiki_ref import fetch_all_roles, get_role_desc, get_role_hyperlink, IMAGE_URL
from general_layout import BackButton, SwitchButton, LazyLayoutView, best_row_length


# region Data

roles_config: dict[int, tuple[str, configparser.ConfigParser] | None] = {}

filtered_roles: dict[int, dict[RoleTeam, list[str]]] = {}

DEFAULT_CONFIG = load_roles_preset(None)

role_data: dict[tuple[RoleTeam, str, str], RoleDesc] = {}

data: TeamCatRoles = {}

roles_list: RoleAlignment = {}

team_colors = {
    RoleTeam.Crewmate: 0x54baef,
    RoleTeam.Impostor: 0xb70000,
    RoleTeam.Neutral: 0x767676
}

# endregion


# region Helper Functions

def get_roles_preset(guild_id: int) -> tuple[str | None, configparser.ConfigParser]:
    if guild_id not in roles_config:
        roles_config[guild_id] = None

    if roles_config[guild_id] is None:
        return None, DEFAULT_CONFIG

    return roles_config[guild_id]


def set_active_preset(guild_id: int, b: str | None):
    config = load_roles_preset((guild_id, b) if b else None)
    roles_config[guild_id] = (b, config) if b else None
    filtered_roles[guild_id] = {}


def load_data():
    global data
    global roles_list
    if len(data) == 0:
        data, roles_list = fetch_all_roles()


def get_role_list():
    load_data()
    return roles_list.items()

# endregion


# region Roles

class RoleContainer(Container):
    def __init__(self, data: RoleDesc):
        super().__init__(accent_color=team_colors[data.alignment.team])
        self.add_item(Section(
            TextDisplay(f'## {get_role_hyperlink(data)}'),
            TextDisplay(f'### {data.description}'),
            TextDisplay(f"**Alignment: {data.alignment}**"),
            accessory=Thumbnail(IMAGE_URL.format(icon=data.name)),
        ))
        self.add_item(TextDisplay(data.overview))
        if len(data.abilities) > 0:
            self.add_item(Separator(visible=False))
            self.add_item(TextDisplay("### Abilities:"))
            for ability in data.abilities:
                self.add_item(Section(
                    TextDisplay(f"**{ability.name}**"),
                    TextDisplay(f"{ability.description}"),
                    accessory=Thumbnail(ability.icon_url)
                ))


class RoleLayout(LazyLayoutView):
    def __init__(self, alignment: AlignData, name: str, parent_view: LayoutView | None):
        super().__init__(parent_view)
        self.team = alignment.team
        self.category = alignment.category
        self.name = name

    def _load_view(self):
        role_key = (self.team, self.category, self.name)
        if role_key not in role_data:
            role_data[role_key] = get_role_desc(self.team, self.category.lower(), self.name)
        self.add_item(RoleContainer(role_data[role_key]))
        if self.parent_view:
            self.add_item(ActionRow(BackButton(self.parent_view)))

# endregion


# region Category

class CategoryContainer(Container):
    def __init__(self, alignment: AlignData, parent_view: LayoutView, guild_id: int, filtered: bool):
        team = alignment.team
        category = alignment.category
        super().__init__(accent_color=team_colors[team])
        self.add_item(TextDisplay(f"## {team.name} {category} Roles"))
        action_row = ActionRow()
        roles = data[team][category]
        if filtered:
            roles = [c_role for c_role in roles if c_role in filtered_roles[guild_id][team]]
        max_name = max([len(role) for role in roles])
        row_len = best_row_length(len(roles), 5)
        for role in roles:
            if len(action_row.children) == row_len:
                self.add_item(action_row)
                action_row = ActionRow()
            padding = (max_name - len(role)) / 2
            action_row.add_item(SwitchButton(
                RoleLayout(alignment, role, parent_view),
                f"\u200b{' ' * math.ceil(padding)}{role}{' ' * math.floor(padding)}\u200b"
            ))
        if len(action_row.children) > 0:
            self.add_item(action_row)


class CategoryLayout(LazyLayoutView):
    _guild_id: int
    _filtered: bool

    def __init__(self, alignment: AlignData, parent_view: LayoutView, guild_id: int, filtered: bool):
        super().__init__(parent_view)
        self.alignment = alignment
        self._filtered = filtered
        self._guild_id = guild_id

    def _load_view(self):
        self.add_item(CategoryContainer(self.alignment, self, self._guild_id, self._filtered))
        if self.parent_view:
            self.add_item(ActionRow(BackButton(self.parent_view)))

# endregion


# region Teams

class TeamContainer(Container):
    def __init__(self, team: RoleTeam, parent_view: LayoutView, guild_id: int, filtered: bool):
        super().__init__(accent_color=team_colors[team])
        self.add_item(TextDisplay(f"## {team.name} Roles"))

        for cat_n, cat_roles in data[team].items():
            if filtered:
                cat_roles = [c_role for c_role in cat_roles if c_role in filtered_roles[guild_id][team]]
            if len(cat_roles) == 0:
                continue
            self.add_item(Section(
                TextDisplay(f"### {cat_n}"),
                accessory=SwitchButton(
                    CategoryLayout(AlignData(team, cat_n), parent_view, guild_id, filtered),
                    "View"
                )
            ))
            self.add_item(TextDisplay(', '.join(cat_roles)))
            self.add_item(Separator(visible=False))


class TeamLayout(LayoutView):
    def __init__(self, team: RoleTeam, parent_view: LayoutView, guild_id: int, filtered: bool):
        super().__init__(timeout=None)
        self.add_item(TeamContainer(team, self, guild_id, filtered))
        if parent_view:
            self.add_item(ActionRow(BackButton(parent_view)))

# endregion


# region Main

class MongyTeamSelect(Select):
    _guild_id: int
    _filtered: bool

    def __init__(self, guild_id: int, filtered: bool):
        super().__init__(
            placeholder="Select the team of the Role...",
            options=[
                SelectOption(label=team.name, value=str(team.value))
                for team in RoleTeam
            ]
        )
        self._filtered = filtered
        self.guild_id = guild_id
        load_data()

    async def callback(self, interaction: discord.Interaction):
        team = RoleTeam(int(self.values[0]))
        await interaction.response.edit_message(
            view=TeamLayout(team, self.view, self.guild_id, self._filtered)
        )


class MongyLayout(LayoutView):
    def __init__(self, guild_id: int, filtered: bool):
        super().__init__()
        if guild_id not in filtered_roles or len(filtered_roles[guild_id]) == 0:
            filtered_roles[guild_id] = active_config_roles(get_roles_preset(guild_id)[1])

        self.add_item(ActionRow(MongyTeamSelect(guild_id, filtered)))

# endregion
