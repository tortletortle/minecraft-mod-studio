from __future__ import annotations

import json
import math
import re
from typing import Any

from creature_studio.compiler import GenerationError

from .project_ir import DOMAIN_KINDS


_RESOURCE_PATH = re.compile(r"^[a-z0-9_.-]+(?:/[a-z0-9_.-]+)*$")
_NAMESPACED_ID = re.compile(r"^[a-z0-9_.-]+:[a-z0-9_./-]+$")
_INGREDIENT_ID = re.compile(r"^(?:[a-z0-9_.-]+:)?[a-z0-9_.-]+(?:/[a-z0-9_.-]+)*$")
_CREATIVE_TABS = {
    "building_blocks": "BUILDING_BLOCKS",
    "tools_and_utilities": "TOOLS_AND_UTILITIES",
    "combat": "COMBAT",
    "ingredients": "INGREDIENTS",
    "spawn_eggs": "SPAWN_EGGS",
    "food_and_drink": "FOOD_AND_DRINK",
}


def _json_text(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    except (TypeError, ValueError) as exc:
        raise GenerationError("Domain resource is not JSON serializable: " + str(exc)) from exc


def _add_file(files: dict[str, str | bytes], path: str, content: str | bytes, asset_id: str) -> None:
    if path in files:
        raise GenerationError("domain assets produce a duplicate generated path {} (asset {})".format(path, asset_id))
    files[path] = content


def _resource_path(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 128 or not _RESOURCE_PATH.fullmatch(value):
        raise GenerationError(label + " must be a lowercase resource path without traversal segments")
    if any(part in {"", ".", ".."} for part in value.split("/")):
        raise GenerationError(label + " contains an unsafe path segment")
    return value


def _namespaced_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or len(value) > 256 or not _NAMESPACED_ID.fullmatch(value):
        raise GenerationError(label + " must be a namespaced Minecraft identifier")
    return value


def _java_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def _java_constant(value: str, prefix: str, used: set[str]) -> str:
    result = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").upper()
    if not result or result[0].isdigit():
        result = prefix + "_" + result
    candidate = prefix + "_" + result
    base = candidate
    suffix = 2
    while candidate in used:
        candidate = base + "_" + str(suffix)
        suffix += 1
    used.add(candidate)
    return candidate


def _item_properties(asset: dict[str, Any]) -> dict[str, Any]:
    properties = asset["properties"]
    max_stack = properties.get("maxStackSize", 64)
    if type(max_stack) is not int or not 1 <= max_stack <= 99:
        raise GenerationError("item {} maxStackSize must be an integer from 1 to 99".format(asset["id"]))
    fire_resistant = properties.get("fireResistant", False)
    if type(fire_resistant) is not bool:
        raise GenerationError("item {} fireResistant must be a boolean".format(asset["id"]))
    tab = properties.get("creativeTab", "ingredients")
    if not isinstance(tab, str) or tab not in _CREATIVE_TABS:
        raise GenerationError("item {} has an unsupported creativeTab".format(asset["id"]))
    parent = properties.get("modelParent", "minecraft:item/generated")
    if not isinstance(parent, str) or parent not in {"minecraft:item/generated", "minecraft:item/handheld"}:
        raise GenerationError("item {} modelParent must be minecraft:item/generated or minecraft:item/handheld".format(asset["id"]))
    texture = properties.get("texture", "minecraft:item/iron_ingot")
    return {
        "maxStackSize": max_stack,
        "fireResistant": fire_resistant,
        "creativeTab": tab,
        "modelParent": parent,
        "texture": _namespaced_id(texture, "item {} texture".format(asset["id"])),
    }


def _block_properties(asset: dict[str, Any]) -> dict[str, Any]:
    properties = asset["properties"]
    hardness = properties.get("hardness", 1.5)
    resistance = properties.get("resistance", max(1.5, float(hardness) * 3.0) if isinstance(hardness, (int, float)) else 6.0)
    for label, value in (("hardness", hardness), ("resistance", resistance)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or not 0 <= float(value) <= 3600000:
            raise GenerationError("block {} {} must be a finite number from 0 to 3600000".format(asset["id"], label))
    correct_tool = properties.get("requiresCorrectToolForDrops", False)
    if type(correct_tool) is not bool:
        raise GenerationError("block {} requiresCorrectToolForDrops must be a boolean".format(asset["id"]))
    tab = properties.get("creativeTab", "building_blocks")
    if not isinstance(tab, str) or tab not in _CREATIVE_TABS:
        raise GenerationError("block {} has an unsupported creativeTab".format(asset["id"]))
    texture = properties.get("texture", "minecraft:block/stone")
    return {
        "hardness": float(hardness),
        "resistance": float(resistance),
        "requiresCorrectToolForDrops": correct_tool,
        "creativeTab": tab,
        "texture": _namespaced_id(texture, "block {} texture".format(asset["id"])),
    }


def _native_definition(asset: dict[str, Any], kind: str) -> tuple[str, dict[str, Any]]:
    properties = asset["properties"]
    definition = properties.get("json", properties.get("definition"))
    if not isinstance(definition, dict):
        raise GenerationError("{} {} must provide a native JSON object in properties.json or properties.definition".format(kind, asset["id"]))
    path = _resource_path(properties.get("path", asset["id"]), "{} {} path".format(kind, asset["id"]))
    return path, definition


def _validate_shapeless_ingredients(definition: dict[str, Any], recipe_id: str) -> None:
    ingredients = definition.get("ingredients")
    if not isinstance(ingredients, list) or not 1 <= len(ingredients) <= 9:
        raise GenerationError(f"recipe {recipe_id} requires 1-9 shapeless ingredients")
    for ingredient in ingredients:
        choices = ingredient if isinstance(ingredient, list) else [ingredient]
        if not choices or any(
            not isinstance(choice, str)
            or not _INGREDIENT_ID.fullmatch(choice.removeprefix("#"))
            or (isinstance(ingredient, list) and choice.startswith("#"))
            for choice in choices
        ):
            raise GenerationError(
                f"recipe {recipe_id}: use an item ID, #tag or list of item IDs "
                "for each 26.2 ingredient; legacy item/tag objects are unsupported"
            )


def _build_registration_source(mod_id: str, items: list[tuple[dict[str, Any], dict[str, Any]]], blocks: list[tuple[dict[str, Any], dict[str, Any]]]) -> str:
    used: set[str] = set()
    declarations: list[str] = []
    item_tabs: dict[str, list[str]] = {}
    block_tabs: dict[str, list[str]] = {}

    for asset, props in items:
        field = _java_constant(asset["id"], "ITEM", used)
        chain = "new Item.Properties().stacksTo({})".format(props["maxStackSize"])
        if props["fireResistant"]:
            chain += ".fireResistant()"
        declarations.append(
            "    public static final Item {} = registerItem({}, {});".format(
                field, _java_string(asset["id"]), chain
            )
        )
        item_tabs.setdefault(props["creativeTab"], []).append(field)

    for asset, props in blocks:
        field = _java_constant(asset["id"], "BLOCK", used)
        declarations.append(
            "    public static final Block {} = registerBlock({}, {}, {}, {});".format(
                field,
                _java_string(asset["id"]),
                "{:.4f}F".format(props["hardness"]),
                "{:.4f}F".format(props["resistance"]),
                "true" if props["requiresCorrectToolForDrops"] else "false",
            )
        )
        block_tabs.setdefault(props["creativeTab"], []).append(field)

    tab_lines = []
    for tab, fields in sorted(item_tabs.items()):
        tab_lines.append(
            "        CreativeModeTabEvents.modifyOutputEvent(CreativeModeTabs.{}).register(tab -> {{ {} }});".format(
                _CREATIVE_TABS[tab],
                " ".join("tab.accept({});".format(field) for field in fields),
            )
        )
    for tab, fields in sorted(block_tabs.items()):
        tab_lines.append(
            "        CreativeModeTabEvents.modifyOutputEvent(CreativeModeTabs.{}).register(tab -> {{ {} }});".format(
                _CREATIVE_TABS[tab],
                " ".join("tab.accept({}.asItem());".format(field) for field in fields),
            )
        )

    return """package com.example.{mod_id};

import net.fabricmc.fabric.api.creativetab.v1.CreativeModeTabEvents;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.item.CreativeModeTabs;
import net.minecraft.world.item.Item;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.state.BlockBehaviour;

public final class ModDomainContent {{
{declarations}

    private static Item registerItem(String name, Item.Properties properties) {{
        ResourceKey<Item> key = ResourceKey.create(
            Registries.ITEM,
            Identifier.fromNamespaceAndPath(ModMain.MOD_ID, name)
        );
        return Registry.register(BuiltInRegistries.ITEM, key, new Item(properties.setId(key)));
    }}

    private static Block registerBlock(String name, float hardness, float resistance, boolean requiresTool) {{
        Identifier identifier = Identifier.fromNamespaceAndPath(ModMain.MOD_ID, name);
        ResourceKey<Block> blockKey = ResourceKey.create(Registries.BLOCK, identifier);
        BlockBehaviour.Properties properties = BlockBehaviour.Properties.ofFullCopy(Blocks.STONE)
            .strength(hardness, resistance);
        if (requiresTool) {{
            properties = properties.requiresCorrectToolForDrops();
        }}
        Block block = Registry.register(
            BuiltInRegistries.BLOCK,
            blockKey,
            new Block(properties.setId(blockKey))
        );
        ResourceKey<Item> itemKey = ResourceKey.create(Registries.ITEM, identifier);
        BlockItem blockItem = new BlockItem(
            block,
            new Item.Properties().useBlockDescriptionPrefix().setId(itemKey)
        );
        Registry.register(BuiltInRegistries.ITEM, itemKey, blockItem);
        return block;
    }}

    public static void initialize() {{
{tab_lines}
    }}

    private ModDomainContent() {{}}
}}
""".format(
        mod_id=mod_id,
        declarations="\n".join(declarations) if declarations else "",
        tab_lines="\n".join(tab_lines) if tab_lines else "",
    )


def generate_domain_assets(project: dict[str, Any], project_ir: dict[str, Any]) -> dict[str, Any]:
    """Generate the currently supported Fabric Java registrations and native data resources."""
    mod_id = project["project"]["modId"]
    assets = project_ir["assets"]
    files: dict[str, str | bytes] = {}
    language: dict[str, str] = {}
    generated = {kind: 0 for kind in ("items", "blocks", "recipes", "loot_tables", "advancements")}
    warnings: list[dict[str, Any]] = []

    item_assets = assets.get("items", [])
    block_assets = assets.get("blocks", [])
    normalized_items = [(asset, _item_properties(asset)) for asset in item_assets]
    normalized_blocks = [(asset, _block_properties(asset)) for asset in block_assets]

    if normalized_items or normalized_blocks:
        package_path = "src/main/java/com/example/{}/ModDomainContent.java".format(mod_id)
        _add_file(files, package_path, _build_registration_source(mod_id, normalized_items, normalized_blocks), "domain-registrations")
        generated["items"] = len(normalized_items)
        generated["blocks"] = len(normalized_blocks)

    for asset, props in normalized_items:
        object_id = asset["id"]
        language["item.{}.{}".format(mod_id, object_id)] = asset["name"]
        texture = props["texture"]
        _add_file(files, "src/main/resources/assets/{}/models/item/{}.json".format(mod_id, object_id), _json_text({
            "parent": props["modelParent"],
            "textures": {"layer0": texture},
        }), object_id)
        _add_file(files, "src/main/resources/assets/{}/items/{}.json".format(mod_id, object_id), _json_text({
            "model": {"type": "minecraft:model", "model": "{}:item/{}".format(mod_id, object_id)},
        }), object_id)

    for asset, props in normalized_blocks:
        object_id = asset["id"]
        language["block.{}.{}".format(mod_id, object_id)] = asset["name"]
        _add_file(files, "src/main/resources/assets/{}/models/block/{}.json".format(mod_id, object_id), _json_text({
            "parent": "minecraft:block/cube_all",
            "textures": {"all": props["texture"]},
        }), object_id)
        _add_file(files, "src/main/resources/assets/{}/blockstates/{}.json".format(mod_id, object_id), _json_text({
            "variants": {"": {"model": "{}:block/{}".format(mod_id, object_id)}},
        }), object_id)
        _add_file(files, "src/main/resources/assets/{}/items/{}.json".format(mod_id, object_id), _json_text({
            "model": {"type": "minecraft:model", "model": "{}:block/{}".format(mod_id, object_id)},
        }), object_id)

    for asset in assets.get("recipes", []):
        path, definition = _native_definition(asset, "recipe")
        if not isinstance(definition.get("type"), str) or not _NAMESPACED_ID.fullmatch(definition["type"]):
            raise GenerationError("recipe {} must declare a namespaced type".format(asset["id"]))
        if definition["type"] == "minecraft:crafting_shapeless":
            _validate_shapeless_ingredients(definition, asset["id"])
        _add_file(files, "src/main/resources/data/{}/recipe/{}.json".format(mod_id, path), _json_text(definition), asset["id"])
        generated["recipes"] += 1

    for asset in assets.get("loot_tables", []):
        path, definition = _native_definition(asset, "loot table")
        if not isinstance(definition.get("type"), str) or not _NAMESPACED_ID.fullmatch(definition["type"]):
            raise GenerationError("loot table {} must declare a namespaced type".format(asset["id"]))
        if not isinstance(definition.get("pools"), list):
            raise GenerationError("loot table {} must contain a pools array".format(asset["id"]))
        _add_file(files, "src/main/resources/data/{}/loot_table/{}.json".format(mod_id, path), _json_text(definition), asset["id"])
        generated["loot_tables"] += 1

    for asset in assets.get("advancements", []):
        path, definition = _native_definition(asset, "advancement")
        criteria = definition.get("criteria")
        if not isinstance(criteria, dict) or not criteria:
            raise GenerationError("advancement {} must contain a non-empty criteria object".format(asset["id"]))
        for criterion_name, criterion in criteria.items():
            if not isinstance(criterion_name, str) or not isinstance(criterion, dict):
                raise GenerationError("advancement {} has an invalid criterion".format(asset["id"]))
            if not isinstance(criterion.get("trigger"), str) or not _NAMESPACED_ID.fullmatch(criterion["trigger"]):
                raise GenerationError("advancement {} criterion {} must declare a namespaced trigger".format(asset["id"], criterion_name))
        _add_file(files, "src/main/resources/data/{}/advancement/{}.json".format(mod_id, path), _json_text(definition), asset["id"])
        generated["advancements"] += 1

    if language:
        _add_file(files, "src/main/resources/assets/{}/lang/en_us.json".format(mod_id), _json_text(language), "domain-language")

    unsupported = {
        kind: len(rows)
        for kind, rows in assets.items()
        if kind not in generated and rows
    }
    if unsupported:
        warnings.append({
            "code": "DOMAIN_BACKEND_NOT_IMPLEMENTED",
            "message": "These object kinds remain editable in Project IR but do not yet have a Fabric generator.",
            "assetCounts": unsupported,
        })

    return {
        "files": files,
        "report": {
            "status": "generated" if files else "no_supported_assets",
            "generatedAssets": generated,
            "unsupportedAssetCounts": unsupported,
            "warnings": warnings,
            "backend": "fabric-26.2",
            "runtimeVerification": "not_run",
            "nativeJsonValidation": "structural_only",
        },
    }
