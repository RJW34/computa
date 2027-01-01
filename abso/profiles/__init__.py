"""Game optimization profiles."""

from abso.profiles.base import BaseProfile
from abso.profiles.catalog import (
    PROFILE_CATALOG,
    get_profile_instances,
    get_profile_manifest,
    resolve_profile_id,
)
from abso.profiles.counter_strike_2 import (
    CounterStrike2GSyncCaptureProfile,
    CounterStrike2GSyncHDRCaptureProfile,
    CounterStrike2GSyncHDRProfile,
    CounterStrike2GSyncProfile,
    CounterStrike2HDRProfile,
    CounterStrike2Profile,
)
from abso.profiles.deadlock import (
    DeadlockGSyncHDRProfile,
    DeadlockGSyncProfile,
    DeadlockHDRProfile,
    DeadlockProfile,
)
from abso.profiles.diablo4 import Diablo4Profile, Diablo4SDRProfile
from abso.profiles.fortnite import (
    FortniteGSyncCaptureProfile,
    FortniteGSyncHDRCaptureProfile,
    FortniteGSyncHDRProfile,
    FortniteHDRProfile,
    FortniteProfile,
)
from abso.profiles.marvel_rivals import MarvelRivalsHDRProfile, MarvelRivalsSDRProfile
from abso.profiles.overwatch2 import (
    Overwatch2GSyncCaptureProfile,
    Overwatch2GSyncHDRCaptureProfile,
    Overwatch2GSyncHDRProfile,
    Overwatch2GSyncProfile,
    Overwatch2NoSyncHDRProfile,
    Overwatch2Profile,
)
from abso.profiles.pacdeluxe import PACDeluxeCaptureProfile, PACDeluxeProfile
from abso.profiles.pokemon_auto_chess import PokemonAutoChessProfile
from abso.profiles.productivity_oled import ProductivityOLEDProfile
from abso.profiles.rivals2 import Rivals2Profile
from abso.profiles.rivals2_300hz_max import Rivals2_300HzMaxProfile
from abso.profiles.rivals2_gsync import (
    Rivals2GSyncCaptureProfile,
    Rivals2GSyncHDRCaptureProfile,
    Rivals2GSyncHDRProfile,
    Rivals2GSyncProfile,
)
from abso.profiles.rivals2_nosync import Rivals2NoSyncHDRProfile, Rivals2NoSyncProfile
from abso.profiles.rocket_league import (
    RocketLeagueGSyncCaptureProfile,
    RocketLeagueGSyncHDRCaptureProfile,
    RocketLeagueGSyncHDRProfile,
    RocketLeagueGSyncProfile,
    RocketLeagueHDRProfile,
    RocketLeagueProfile,
)
from abso.profiles.ryujinx_ssbu import RyujinxSSBUCaptureProfile, RyujinxSSBUProfile
from abso.profiles.slippi_melee import (
    SlippiMeleeCaptureProfile,
    SlippiMeleeConsoleParityHDRProfile,
    SlippiMeleeConsoleParityProfile,
    SlippiMeleeGSyncCaptureProfile,
    SlippiMeleeGSyncHDRCaptureProfile,
    SlippiMeleeGSyncHDRProfile,
    SlippiMeleeGSyncProfile,
    SlippiMeleeHDRCaptureProfile,
    SlippiMeleeHDRProfile,
    SlippiMeleeProfile,
    SlippiMeleeUniversalHDRProfile,
    SlippiMeleeUniversalProfile,
)

__all__ = [
    "BaseProfile",
    "SlippiMeleeConsoleParityProfile",
    "SlippiMeleeConsoleParityHDRProfile",
    "SlippiMeleeProfile",
    "SlippiMeleeHDRProfile",
    "SlippiMeleeCaptureProfile",
    "SlippiMeleeHDRCaptureProfile",
    "SlippiMeleeGSyncProfile",
    "SlippiMeleeGSyncHDRProfile",
    "SlippiMeleeGSyncCaptureProfile",
    "SlippiMeleeGSyncHDRCaptureProfile",
    "SlippiMeleeUniversalProfile",
    "SlippiMeleeUniversalHDRProfile",
    "Rivals2Profile",
    "Rivals2NoSyncProfile",
    "Rivals2NoSyncHDRProfile",
    "Rivals2_300HzMaxProfile",
    "Rivals2GSyncProfile",
    "Rivals2GSyncCaptureProfile",
    "Rivals2GSyncHDRProfile",
    "Rivals2GSyncHDRCaptureProfile",
    "Diablo4Profile",
    "Diablo4SDRProfile",
    "FortniteProfile",
    "FortniteHDRProfile",
    "FortniteGSyncHDRProfile",
    "FortniteGSyncCaptureProfile",
    "FortniteGSyncHDRCaptureProfile",
    "MarvelRivalsSDRProfile",
    "MarvelRivalsHDRProfile",
    "Overwatch2Profile",
    "Overwatch2NoSyncHDRProfile",
    "Overwatch2GSyncProfile",
    "Overwatch2GSyncHDRProfile",
    "Overwatch2GSyncCaptureProfile",
    "Overwatch2GSyncHDRCaptureProfile",
    "DeadlockProfile",
    "DeadlockHDRProfile",
    "DeadlockGSyncProfile",
    "DeadlockGSyncHDRProfile",
    "CounterStrike2Profile",
    "CounterStrike2HDRProfile",
    "CounterStrike2GSyncProfile",
    "CounterStrike2GSyncCaptureProfile",
    "CounterStrike2GSyncHDRProfile",
    "CounterStrike2GSyncHDRCaptureProfile",
    "RocketLeagueProfile",
    "RocketLeagueHDRProfile",
    "RocketLeagueGSyncProfile",
    "RocketLeagueGSyncHDRProfile",
    "RocketLeagueGSyncCaptureProfile",
    "RocketLeagueGSyncHDRCaptureProfile",
    "PokemonAutoChessProfile",
    "PACDeluxeProfile",
    "PACDeluxeCaptureProfile",
    "ProductivityOLEDProfile",
    "RyujinxSSBUProfile",
    "RyujinxSSBUCaptureProfile",
    "PROFILE_CATALOG",
    "get_profile_manifest",
    "resolve_profile_id",
    "get_all_profiles",
]


def get_all_profiles() -> dict[str, BaseProfile]:
    """Get all available game profiles.

    Returns:
        Dictionary mapping profile ID to profile instance.
    """
    return get_profile_instances()
