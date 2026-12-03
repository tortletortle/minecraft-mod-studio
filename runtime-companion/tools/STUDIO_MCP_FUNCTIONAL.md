# Studio MCP functional bridge (initial integration)

## Local setup

Python 3.12+ is required. From the repository root:

```bash
python -m pip install -r runtime-companion/requirements-mcp.txt
python -m unittest discover -s runtime-companion/tests -v
```

Copy `.mcp.json.example` to the MCP client's configuration location (or merge its
`mcpServers.minecraft-mod-studio` entry). Set `MMS_STUDIO_PROJECT_PATH` to a
writable project JSON path. The server creates a starter project when
`studio_project_create` is called.

## Implemented in this increment

- File-backed project create/open/save/snapshot and metadata updates.
- CRUD/list/get/clone for the asset groups that map to the existing V2.5
  project schema (items, blocks, mobs/entities, quests, effects, GUIs).
- Basic dependency graph, asset manifest and schema-independent sanity checks.
- Atomic JSON writes, immutable UIDs, duplicate ID checks and referenced-resource
  deletion protection.

## Explicitly not complete

This is not yet the full StudioCore implementation. The browser source
`Minecraft_Mod_Studio_V19.html` remains the authoritative implementation for
migration, full validation, source generation and export. The MCP tools for
recipes, advancements, world generation, audio/texture, tags/loot tables,
resource import/binding, mount plans and Fabric export still need adapters to
the matching StudioCore functions. The server must return partial/not-available
rather than claim those operations succeeded.

Do not point this prototype at a valuable production project without a backup.
