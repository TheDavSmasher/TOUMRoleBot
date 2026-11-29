import io
import re
import pathlib
import configparser
from typing import Callable

from role_types import RoleTeam

ROLE_ACTIVE_PATTERN = re.compile(r"(\w+) TownOfUs\.Roles\.(\w+)\.(\w+)Role", re.IGNORECASE)
STORAGE_PATH = pathlib.Path("storage")
PRESETS_PATH = STORAGE_PATH / "conf"
DEFAULT_PRESET_PATH = PRESETS_PATH / "Default.cfg"

StrOrPath = str | pathlib.Path


def guild_preset_path(guild_id: int, *, create_folder: bool = False, preset: str | None = None) -> pathlib.Path:
    path = PRESETS_PATH.joinpath(str(guild_id))

    if create_folder and not path.exists():
        path.mkdir()

    if preset:
        path = path.joinpath(f"{preset}.cfg")

    return path


def load_config(p: StrOrPath | bytes, req_key: str) -> configparser.ConfigParser:
    config = configparser.ConfigParser()
    if isinstance(p, bytes):
        config.read_file(io.StringIO(p.decode()))
    else:
        config.read(p)
    if req_key not in config:
        raise configparser.ParsingError("Failed to read config file. Please check the file contents.")

    return config


def load_roles_preset(p: tuple[int, str] | bytes | None) -> configparser.ConfigParser:
    path: pathlib.Path | bytes
    if p is None:
        path = DEFAULT_PRESET_PATH

    elif isinstance(p, bytes):
        path = p

    else:
        guild_id, preset = p
        path = guild_preset_path(guild_id, preset=preset)

        if not path.exists():
            raise configparser.Error(f"File {path} does not exist.")

    return load_config(path, "Roles")


def read_storage(name: StrOrPath, req_key: str = "FileExists") -> configparser.ConfigParser:
    return load_config(_str_to_path(STORAGE_PATH, name), req_key)


def write_to_storage(config: configparser.ConfigParser, path: StrOrPath, req_key: str | None = "FileExists") -> configparser.ConfigParser:
    if req_key and req_key not in config:
        config.add_section(req_key)

    with _str_to_path(STORAGE_PATH, path).open("w") as f:
        config.write(f)

    return config


def _str_to_path(parent: pathlib.Path, path: StrOrPath) -> pathlib.Path:
    if isinstance(path, pathlib.Path):
        return path

    return parent.joinpath(path)


def mod_config_roles(
        config: configparser.ConfigParser,
        role_pred: Callable[[re.Match[str], int, re.Match[str], int], bool] | None = None
) -> dict[RoleTeam, list[str]]:
    roles_config = config.items("Roles")
    roles: dict[RoleTeam, list[str]] = {}
    for team in RoleTeam:
        roles[team] = []
    for i in range(0, len(roles_config), 2):
        num_config, num_val = roles_config[i]
        num_match = ROLE_ACTIVE_PATTERN.search(num_config)
        chance_config, chance_val = roles_config[i + 1]
        chance_match = ROLE_ACTIVE_PATTERN.search(chance_config)
        if (not num_match or not chance_match or
                (team := num_match.group(2)) != chance_match.group(2) or
                (role := num_match.group(3)) != chance_match.group(3) or
                team.startswith("hns") or role_pred and
                role_pred(num_match, int(num_val), chance_match, int(chance_val))):
            continue
        r_team = RoleTeam[team.capitalize()]
        roles[r_team].append(role.removesuffix("tou").capitalize())

    return roles


def active_config_roles(config: configparser.ConfigParser) -> dict[RoleTeam, list[str]]:
    return mod_config_roles(
        config,
        lambda num_match, num_val, chance_match, chance_val:
        num_match.group(1) != "num" or num_val <= 0 or
        chance_match.group(1) != "chance" or chance_val <= 0
    )
