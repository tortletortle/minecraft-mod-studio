from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool, StrictInt

from .live_debugger_client import BridgeClient, BridgeError


UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
ANIMATION_PATTERN = r"^[A-Za-z0-9_.:-]{1,48}$"
ATTRIBUTE_LIMITS = {
    "max_health": (1.0, 1024.0),
    "attack_damage": (0.0, 256.0),
    "movement_speed": (0.0, 4.0),
}


def register_live_debugger_tools(server: MCPServer, connection_file: Path | None) -> list[str]:
    """Register the typed, bounded runtime tools against an optional local Fabric companion."""
    lock = threading.Lock()
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
    transient = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
    controlled = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

    def request(command: str, **arguments: Any) -> dict[str, Any]:
        if connection_file is None or not connection_file.is_file():
            return {
                "status": "runtime_unavailable",
                "reason": "connection_file_not_configured",
                "message": "Start a compatible single-player Fabric Companion and configure its connection.json.",
            }
        with lock:
            try:
                with BridgeClient(connection_file) as bridge:
                    if command not in bridge.capabilities:
                        return {"status": "unsupported", "reason": "bridge_capability_missing", "capability": command}
                    return bridge.request(command, **arguments)
            except BridgeError as exc:
                return {"status": "runtime_unavailable", "reason": "bridge_rejected", "message": str(exc)}
            except (OSError, ValueError) as exc:
                return {"status": "runtime_unavailable", "reason": "bridge_connection_failed", "message": str(exc)}

    def require_confirmation(confirm: bool, operation: str) -> None:
        if confirm is not True:
            raise ToolError("CONFIRM_REQUIRED: set confirm=true to authorize " + operation)

    @server.tool(annotations=read_only)
    def mms_game_status() -> dict[str, Any]:
        """Read player position, health, view, velocity, dimension and world tick."""
        return request("status")

    @server.tool(annotations=read_only)
    def mms_list_nearby_entities(
        radius: Annotated[float, Field(ge=1.0, le=32.0, allow_inf_nan=False)] = 16.0,
    ) -> dict[str, Any]:
        """List up to 50 loaded entities within 1–32 blocks of the player."""
        return request("entities", radius=radius)

    @server.tool(annotations=read_only)
    def mms_inspect_entity(uuid: Annotated[str, Field(pattern=UUID_PATTERN)]) -> dict[str, Any]:
        """Inspect one loaded entity by UUID without modifying it."""
        return request("inspect_entity", uuid=uuid)

    @server.tool(annotations=read_only)
    def mms_inspect_block(x: StrictInt, y: StrictInt, z: StrictInt) -> dict[str, Any]:
        """Inspect the registry ID and basic state of a block within companion range."""
        return request("block", x=x, y=y, z=z)

    @server.tool(annotations=read_only)
    def mms_read_entity_attributes(uuid: Annotated[str, Field(pattern=UUID_PATTERN)]) -> dict[str, Any]:
        """Read server-authoritative base/effective attributes for a generated Studio mob."""
        return request("entity_attributes", uuid=uuid)

    @server.tool(annotations=controlled)
    def mms_move_player(
        forward: Annotated[float, Field(ge=-1.0, le=1.0, allow_inf_nan=False)],
        strafe: Annotated[float, Field(ge=-1.0, le=1.0, allow_inf_nan=False)],
        ticks: Annotated[StrictInt, Field(ge=1, le=40)] = 10,
        jump: StrictBool = False,
        sprint: StrictBool = False,
        sneak: StrictBool = False,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Move the local test player for at most 40 game ticks; requires confirmation."""
        require_confirmation(confirm, "bounded player movement")
        return request("move", forward=forward, strafe=strafe, ticks=ticks, jump=jump, sprint=sprint, sneak=sneak)

    @server.tool(annotations=transient)
    def mms_look_player(
        yaw: Annotated[float, Field(ge=-180.0, le=180.0, allow_inf_nan=False)],
        pitch: Annotated[float, Field(ge=-90.0, le=90.0, allow_inf_nan=False)],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Change the local test player's camera orientation; requires confirmation."""
        require_confirmation(confirm, "changing the player view")
        return request("look", yaw=yaw, pitch=pitch)

    @server.tool(annotations=transient)
    def mms_stop_player() -> dict[str, Any]:
        """Immediately release movement keys owned by the debugger."""
        return request("stop")

    @server.tool(annotations=controlled)
    def mms_set_entity_attribute(
        uuid: Annotated[str, Field(pattern=UUID_PATTERN)],
        attribute: Literal["max_health", "attack_damage", "movement_speed"],
        value: Annotated[float, Field(ge=0.0, le=1024.0, allow_inf_nan=False)],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Change one allowlisted generated-mob base attribute; requires confirmation."""
        require_confirmation(confirm, "changing a generated mob base attribute")
        minimum, maximum = ATTRIBUTE_LIMITS[attribute]
        if not math.isfinite(value) or not minimum <= value <= maximum:
            raise ToolError("ATTRIBUTE_VALUE_OUT_OF_RANGE: {} must be between {} and {}.".format(attribute, minimum, maximum))
        return request("set_entity_attribute", uuid=uuid, attribute=attribute, value=value, confirm=True)

    @server.tool(annotations=controlled)
    def mms_reset_entity_attributes(
        uuid: Annotated[str, Field(pattern=UUID_PATTERN)],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Restore supported generated-mob base attributes from generated Rig defaults."""
        require_confirmation(confirm, "resetting generated mob attributes")
        return request("reset_entity_attributes", uuid=uuid, confirm=True)

    @server.tool(annotations=transient)
    def mms_trigger_animation(
        uuid: Annotated[str, Field(pattern=UUID_PATTERN)],
        animation_id: Annotated[str, Field(pattern=ANIMATION_PATTERN)],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Trigger one named animation on a generated Studio mob; requires confirmation."""
        require_confirmation(confirm, "triggering a generated mob animation")
        return request("trigger_animation", uuid=uuid, animation_id=animation_id)

    return [
        "mms_game_status", "mms_list_nearby_entities", "mms_inspect_entity",
        "mms_inspect_block", "mms_read_entity_attributes", "mms_move_player",
        "mms_look_player", "mms_stop_player", "mms_set_entity_attribute",
        "mms_reset_entity_attributes", "mms_trigger_animation",
    ]
