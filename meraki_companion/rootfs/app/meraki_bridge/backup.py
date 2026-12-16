"""Import and export. The full backup opens in Companion for Android and here."""

from . import library as lib
from .care import check_care, check_heat, check_usage
from .journal import read_companion

FULL = "meraki-companion-backup-v2"


def parse(root):
    """Check everything before anything is saved. Returns the parts that were found."""
    parts = dict(shots=[], bags=[], recipes=[], photos={}, care=None, usage=None, heat=None, skipped=0)
    if isinstance(root, list):
        root = dict(shots=root)
    if not isinstance(root, dict):
        raise ValueError("This is not a Companion backup")
    kind = root.get("format", "")
    if isinstance(kind, str) and kind.startswith("meraki-companion-backup-"):
        if kind not in (FULL, "meraki-companion-backup-v1"):
            raise ValueError("This backup comes from a newer Companion. Update this App first")
    elif "shots" not in root and kind != lib.RECIPES:
        if "samples" not in root:
            raise ValueError("This is not a Companion backup")
        root = dict(shots=[root])
    recipes = root if kind == lib.RECIPES else root.get("recipes")
    if isinstance(recipes, dict):
        if recipes.get("format") != lib.RECIPES or recipes.get("version") != 1:
            raise ValueError("Unsupported recipe backup")
        parts["recipes"] = lib.clean_recipes(recipes["recipes"])
        parts["photos"] = lib.decode_photos(recipes.get("photos", {}))
    parts["bags"] = lib.clean_bags(root.get("bags") or [])
    if root.get("care"):
        parts["care"] = check_care(root["care"])
    if root.get("usage_totals"):
        parts["usage"] = check_usage(root["usage_totals"])
    if root.get("last_heat_up"):
        parts["heat"] = check_heat(root["last_heat_up"])
    for shot in root.get("shots") or []:
        if isinstance(shot, dict) and shot.get("demo"):
            continue
        try:
            parts["shots"].append(read_companion(shot))
        except (ValueError, KeyError, TypeError, IndexError):
            # One unreadable shot must not stop the others from coming across.
            parts["skipped"] += 1
    return parts


def build(shots, library, care):
    """Holds no pairing, address, account or machine identity."""
    usage = dict(care.usage)
    usage.setdefault("machine_periods", [])
    root = dict(
        format=FULL,
        shots=shots,
        bags=library.bags,
        recipes=library.export(),
        usage_totals=usage,
        care={key: care.state[key] for key in ("version", "profile", "reminders", "events", "health")},
        settings={},
    )
    if care.heat.points:
        root["last_heat_up"] = care.heat.saved()
    return root


def build_recipes(library):
    return dict(library.export(), bags=library.bags)
