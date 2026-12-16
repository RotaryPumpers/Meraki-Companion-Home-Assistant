"""Recipes, bean bags and bag photos in Companion's portable formats."""

import base64
import copy
import hashlib
import json
import math
import os
import re
import tempfile
from datetime import date, datetime
from pathlib import Path
from uuid import UUID, uuid4

RECIPES, BAGS = "rp-companion-recipes", "rp-companion-bags"
MAX_PHOTO = 96 * 1024
PHOTO_ID = re.compile(r"[a-f0-9]{64}")


def read(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def write_bytes(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def write(path, value):
    write_bytes(path, json.dumps(value, allow_nan=False, ensure_ascii=False).encode())


def number(value, low, high, label):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"Check the {label}")
    return value


def text(value, limit, label, required=False):
    if value is None and not required:
        return ""
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise ValueError(f"Check the {label}")
    return value.strip()


def clean_recipe(source):
    if not isinstance(source, dict):
        raise ValueError("Invalid recipe")
    row = dict(id=str(UUID(source["id"])), name=text(source.get("name"), 80, "recipe name", True))
    for key, low, high, label in (
        ("dose_g", 0.1, 500, "dose"),
        ("yield_g", 0.1, 500, "yield"),
        ("brew_c", 40, 110, "temperature"),
        ("grind", 0, 100, "grind setting"),
    ):
        row[key] = number(source.get(key), low, high, label)
    if not float(row["grind"]).is_integer():
        raise ValueError("Check the grind setting")
    row["grind"] = int(row["grind"])
    if source.get("yield_max_g") is not None:
        row["yield_max_g"] = number(source["yield_max_g"], row["yield_g"], 500, "yield range")
    for key in ("time_s", "time_max_s"):
        if source.get(key) is not None:
            row[key] = number(source[key], 0.1, 180, "time range")
    if "time_max_s" in row and row["time_max_s"] < row.get("time_s", math.inf):
        raise ValueError("Check the time range")
    if "shot_time_window" in source:
        on = source["shot_time_window"]
        if type(on) is not bool:
            raise ValueError("Check the time range")
        row["shot_time_window"] = on
        if on and not row.get("time_s", math.inf) < row.get("time_max_s", 0):
            raise ValueError("Check the time range")
        if not on:
            row.pop("time_s", None)
            row.pop("time_max_s", None)
    if source.get("bag_id"):
        row["bag_id"] = str(UUID(source["bag_id"]))
    mode = source.get("preinfusion_mode", "keep")
    if mode not in ("keep", "on", "off"):
        raise ValueError("Check the pre-infusion choice")
    if "preinfusion_mode" in source:
        row["preinfusion_mode"] = mode
    if "home_color" in source:
        row["home_color"] = text(source["home_color"], 24, "Home color", True)
        row["home_name"] = text(source.get("home_name"), 24, "Home name")
    photo = source.get("record_photo") or ""
    background = source.get("record_background", "photo" if photo else "standard")
    if background not in ("standard", "home_color", "photo") or (background == "photo" and not photo):
        raise ValueError("Check the bag photo")
    if photo and not PHOTO_ID.fullmatch(photo):
        raise ValueError("Check the bag photo")
    if photo or "record_background" in source:
        row["record_background"] = background
        if photo:
            row["record_photo"] = photo
    row["notes"] = source.get("notes") or ""
    if not isinstance(row["notes"], str) or len(row["notes"]) > 8000:
        raise ValueError("Check the notes")
    return row


def clean_list(rows, clean, limit, label):
    if not isinstance(rows, list) or len(rows) > limit:
        raise ValueError(f"Maximum {limit} {label}")
    result = [clean(row) for row in rows]
    if len({row["id"] for row in result}) != len(result):
        raise ValueError(f"Duplicate {label}")
    return result


def clean_recipes(rows):
    return clean_list(rows, clean_recipe, 200, "recipes")


def clean_bag(source):
    if not isinstance(source, dict):
        raise ValueError("Invalid bean bag")
    bag = dict(id=str(UUID(source["id"])), name=text(source.get("name"), 80, "bean name", True))
    brand = text(source.get("brand"), 80, "roaster")
    if brand:
        bag["brand"] = brand
    for key in ("roast_date", "opened_date"):
        if source.get(key):
            parsed = date.fromisoformat(source[key])
            if not 1900 <= parsed.year <= 2100 or parsed.isoformat() != source[key]:
                raise ValueError("Check the bag dates")
            bag[key] = source[key]
    return bag


def clean_bags(rows):
    return clean_list(rows, clean_bag, 500, "bags")


def bag_snapshot(bag, utc, zone):
    """A shot keeps its own copy of the bag and the age it had that day."""
    snapshot = clean_bag(bag)
    basis = next(
        (b for b, k in (("roasted", "roast_date"), ("opened", "opened_date")) if k in snapshot), None
    )
    if basis:
        start = date.fromisoformat(snapshot["roast_date" if basis == "roasted" else "opened_date"])
        days = (datetime.fromisoformat(utc).astimezone().date() - start).days
        if days >= 0:
            snapshot["age_days"] = days
    return dict(snapshot, age_basis=basis or "unknown", age_recorded_utc=utc, age_timezone=zone)


def check_photo(data):
    if not 4 <= len(data) <= MAX_PHOTO or data[:2] != b"\xff\xd8" or data[-2:] != b"\xff\xd9":
        raise ValueError("That photo could not be used")
    return hashlib.sha256(data).hexdigest()


def decode_photos(photos):
    if not isinstance(photos, dict) or len(photos) > 200:
        raise ValueError("Invalid bag photos")
    result = {}
    for key, value in photos.items():
        data = base64.b64decode(value, validate=True)
        if check_photo(data) != key:
            raise ValueError("A bag photo is damaged")
        result[key] = data
    return result


class Library:
    """The caller holds the App lock. Each save replaces one file atomically."""

    def __init__(self, directory):
        self.recipe_file, self.bag_file = directory / "recipes.json", directory / "bags.json"
        self.photo_dir = directory / "photos"
        saved = read(self.recipe_file, {"recipes": [], "selected": None})
        self.recipes, self.selected = clean_recipes(saved["recipes"]), saved.get("selected")
        self.bags = clean_bags(read(self.bag_file, {"bags": []})["bags"])
        old = directory / "bean.json"
        if old.exists() and not self.bags:
            bean = json.loads(old.read_text())
            bag = dict(id=str(uuid4()), name=bean.get("name"))
            bag.update(roast_date=bean.get("roasted"), opened_date=bean.get("opened"))
            self.save(bags=[clean_bag(bag)])
            old.replace(old.with_suffix(".migrated"))

    def save(self, recipes=None, bags=None, selected=...):
        if bags is not None:
            bags = clean_bags(bags)
            write(self.bag_file, dict(format=BAGS, version=1, bags=bags))
            self.bags = bags
        if recipes is not None or selected is not ...:
            recipes = self.recipes if recipes is None else clean_recipes(recipes)
            selected = self.selected if selected is ... else selected
            if not any(r["id"] == selected for r in recipes):
                selected = None
            write(self.recipe_file, dict(recipes=recipes, selected=selected))
            self.recipes, self.selected = recipes, selected

    def recipe(self, key=None):
        key = key or self.selected
        return copy.deepcopy(next((r for r in self.recipes if r["id"] == key), None))

    def bag(self, key):
        return copy.deepcopy(next((b for b in self.bags if b["id"] == key), None))

    def put(self, data):
        recipe = clean_recipe(data["recipe"])
        bag = data.get("bag")
        if bag:
            bag = clean_bag(dict(bag, id=bag.get("id") or str(uuid4())))
            recipe["bag_id"] = bag["id"]
        if recipe.get("record_photo") and not self.photo(recipe["record_photo"]):
            raise ValueError("Add the bag photo again")
        rows = [recipe if r["id"] == recipe["id"] else r for r in self.recipes]
        if recipe not in rows:
            rows.append(recipe)
        clean_recipes(rows)
        if bag:
            bags = [bag if b["id"] == bag["id"] else b for b in self.bags]
            self.save(bags=bags if bag in bags else [*bags, bag])
        self.save(recipes=rows)

    def delete(self, key):
        self.save(recipes=[r for r in self.recipes if r["id"] != key])

    def photo(self, key):
        if not PHOTO_ID.fullmatch(key):
            return None
        try:
            return (self.photo_dir / f"{key}.jpg").read_bytes()
        except FileNotFoundError:
            return None

    def put_photo(self, data):
        key = check_photo(data)
        if self.photo(key) is None:
            write_bytes(self.photo_dir / f"{key}.jpg", data)
        return key

    def merge(self, recipes, bags, photos):
        """Existing entries are never overwritten. A clash gets a new ID, as in Companion."""
        for data in photos.values():
            self.put_photo(data)
        moved, all_bags = {}, list(self.bags)
        for bag in bags:
            old = bag["id"]
            existing = self.bag(old)
            if existing != bag:
                if existing:
                    bag = dict(bag, id=str(uuid4()))
                all_bags.append(bag)
            moved[old] = bag["id"]
        rows, added = list(self.recipes), 0
        for recipe in recipes:
            if recipe.get("bag_id") in moved:
                recipe = dict(recipe, bag_id=moved[recipe["bag_id"]])
            if recipe.get("record_photo") and not self.photo(recipe["record_photo"]):
                recipe = {k: v for k, v in recipe.items() if k not in ("record_photo", "record_background")}
            existing = self.recipe(recipe["id"])
            if existing == recipe:
                continue
            if existing:
                recipe = dict(recipe, id=str(uuid4()))
            rows.append(recipe)
            added += 1
        clean_recipes(rows)
        self.save(bags=all_bags)
        self.save(recipes=rows)
        return added

    def export(self):
        root = dict(format=RECIPES, version=1, recipes=self.recipes)
        photos = {}
        for recipe in self.recipes:
            data = self.photo(recipe.get("record_photo", ""))
            if data:
                photos[recipe["record_photo"]] = base64.b64encode(data).decode()
        if photos:
            root["photos"] = photos
        return root
