"""Import and export. The full backup opens in Companion for Android and here."""

from . import library as lib
from .care import check_heat, keep_valid, salvage_care, salvage_usage
from .journal import read_companion

FULL = "meraki-companion-backup-v2"


def parse(root):
    """Check everything before anything is saved. Returns the parts that were found."""
    parts = dict(shots=[], bags=[], recipes=[], photos={}, care=None, usage=None, heat=None, skipped=0)
    problems = parts["problems"] = []

    def attempt(label, read):
        """A part that cannot be read is named in the result. The others still come across."""
        try:
            return read()
        except (ValueError, KeyError, TypeError, AttributeError):
            problems.append(label)
            return None

    def some(rows, clean, label):
        rows, lost = keep_valid(rows, clean)
        if lost:
            problems.append(f"{lost} {label}{'' if lost == 1 else 's'}")
        return list({row["id"]: row for row in map(clean, rows)}.values())

    def entries(label, salvage, value):
        result = attempt(label, lambda: salvage(value))
        if result is None:
            return None
        if result[1]:
            problems.append(f"{result[1]} {'entry' if result[1] == 1 else 'entries'} in {label}")
        return result[0]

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
        parts["recipes"] = some(recipes["recipes"], lib.clean_recipe, "recipe")
        parts["photos"] = (
            attempt("the bag photos", lambda: lib.decode_photos(recipes.get("photos", {}))) or {}
        )
    parts["bags"] = some(root.get("bags") or [], lib.clean_bag, "bag")
    if root.get("care"):
        parts["care"] = entries("your Care history", salvage_care, root["care"])
    if root.get("usage_totals"):
        parts["usage"] = entries("your totals", salvage_usage, root["usage_totals"])
    if root.get("last_heat_up"):
        parts["heat"] = attempt("the warm-up graph", lambda: check_heat(root["last_heat_up"]))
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
