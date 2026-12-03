"""File-backed project store for the Studio MCP tools.

The store deliberately uses the same project JSON schema as StudioCore v3.
It is a local bridge for MCP clients; the browser editor remains the schema
authority. Writes are atomic and guarded by a process lock.
"""
from __future__ import annotations
import copy, json, os, re, tempfile, threading, uuid
from pathlib import Path
from typing import Any

_LOCK = threading.RLock()
KINDS = {"items":"items","blocks":"blocks","entities":"mobs","recipes":"recipes",
         "quests":"quests","advancements":"advancements","worldgen":"worldgen",
         "menus":"guis","gui":"guis","sounds":"sounds","particles":"particles",
         "textures":"textures","tags":"tags","loot_tables":"lootTables","effects":"effects"}
MAX_PROJECT_BYTES = 3 * 1024 * 1024

def _default_project() -> dict[str, Any]:
    return {"schemaVersion":3,"name":"Untitled Mod","modId":"example_mod",
            "items":[{"uid":"itm_"+uuid.uuid4().hex[:12],"id":"example_item","name":"Example Item",
                      "kind":"item","rarity":"common","stack":64,"durability":0,"damage":0,
                      "cooldown":0,"pixels":[0]*256,"recipe":[],"tags":[],"lang":{}}],
            "studio":{"blocks":[],"mobs":[],"quests":[],"effects":[],"guis":[],"links":{}}}

class StudioStore:
    def __init__(self, path: str|None=None):
        self.path=Path(path or os.environ.get("MMS_STUDIO_PROJECT_PATH","./.mms/project.json")).expanduser().resolve()
    def _read(self):
        if not self.path.exists(): return None
        raw=self.path.read_text(encoding="utf-8")
        if len(raw.encode())>MAX_PROJECT_BYTES: raise ValueError("PROJECT_TOO_LARGE")
        p=json.loads(raw)
        if not isinstance(p,dict) or p.get("schemaVersion") not in (1,2,3) or not isinstance(p.get("items"),list):
            raise ValueError("INVALID_STUDIO_PROJECT")
        return p
    def _write(self,p):
        raw=json.dumps(p,ensure_ascii=False,indent=2)
        if len(raw.encode())>MAX_PROJECT_BYTES: raise ValueError("PROJECT_TOO_LARGE")
        self.path.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(prefix=".project-",suffix=".json",dir=self.path.parent)
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as f: f.write(raw); f.flush(); os.fsync(f.fileno())
            os.replace(tmp,self.path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    def _project(self,create=False):
        p=self._read()
        if p is None and create: p=_default_project()
        if p is None: raise ValueError("NO_PROJECT_OPEN: call studio_project_create or studio_project_open")
        p.setdefault("studio",{"blocks":[],"mobs":[],"quests":[],"effects":[],"guis":[],"links":{}})
        for k in ("blocks","mobs","quests","effects","guis"): p["studio"].setdefault(k,[])
        p["studio"].setdefault("links",{})
        return p
    def dispatch(self, category:str, name:str, args:dict[str,Any]):
        with _LOCK:
            if name=="studio_project_create":
                p=_default_project(); p["name"]=args.get("name") or p["name"]; p["modId"]=args.get("mod_id") or p["modId"]
                p["target"]={"loader":args.get("loader","fabric"),"minecraft":args.get("minecraft_version","26.2")}
                self._write(p); return {"status":"ok","project":p,"path":str(self.path)}
            if name=="studio_project_open":
                source=args.get("source","")
                path=Path(source).expanduser()
                if path.is_dir(): path=path/"project.json"
                if not path.is_file(): raise ValueError("PROJECT_FILE_NOT_FOUND")
                self.path=path.resolve(); p=self._project(); return {"status":"ok","project":p,"path":str(self.path)}
            p=self._project(create=name=="studio_project_create")
            if name=="studio_project_save":
                self._write(p); return {"status":"ok","path":str(self.path),"format":"json"}
            if name=="studio_project_snapshot":
                snap=self.path.with_name(self.path.stem+"-"+(args.get("label") or "snapshot")+".snapshot.json")
                snap.parent.mkdir(parents=True,exist_ok=True); snap.write_text(json.dumps(p,ensure_ascii=False,indent=2),encoding="utf-8")
                return {"status":"ok","snapshot":str(snap)}
            if name=="studio_project_update_meta":
                for key,arg in (("modId","mod_id"),("name","name"),("version","version")):
                    if args.get(arg): p[key]=args[arg]
                self._write(p); return {"status":"ok","project":p}
            if name=="studio_dependency_graph":
                return {"status":"ok","edges":self._edges(p)}
            if name=="studio_asset_manifest":
                return {"status":"ok","assets":[{"kind":k,"uid":r.get("uid"),"id":r.get("id"),"name":r.get("name")} for k,rs in self._groups(p).items() for r in rs]}
            if name=="studio_validate":
                return {"status":"partial","errors":self._basic_validate(p),"warnings":["Full StudioCore validation requires the browser StudioCore runtime."]}
            if name=="studio_export_diff":
                return {"status":"not_available","reason":"Export diff is not wired until the shared Fabric exporter is extracted from StudioCore."}
            if name=="studio_export":
                return {"status":"not_available","reason":"The authoritative Fabric exporter is embedded in the browser StudioCore; this MCP bridge will not fabricate a JAR or source tree."}
            if name.startswith("studio_telemetry_"): return {"status":"telemetry_tool","tool":name}
            kind=KINDS.get(category)
            if kind is None: raise ValueError("UNSUPPORTED_TOOL_CATEGORY:"+category)
            if kind in ("blocks","mobs","quests","effects","guis"):
                group=p["studio"][kind]
            elif kind=="items": group=p["items"]
            else:
                group=p.setdefault("studio",{}).setdefault(kind,[])
            ref=args.get("ref") or args.get("uid") or args.get("id")
            if name.endswith("_list"):
                q=str(args.get("query","")).lower()
                return {"status":"ok","kind":kind,"resources":[r for r in group if not q or q in json.dumps(r,ensure_ascii=False).lower()]}
            if name.endswith("_get"):
                found=self._find(group,ref); return {"status":"ok","resource":found}
            if name.endswith("_delete"):
                found=self._find(group,ref)
                if self._is_referenced(p,found.get("uid")): raise ValueError("RESOURCE_STILL_REFERENCED")
                group.remove(found); self._write(p); return {"status":"ok","deleted":ref}
            if name.endswith("_clone"):
                found=copy.deepcopy(self._find(group,ref)); found["uid"]=kind[:3]+"_"+uuid.uuid4().hex[:12]
                found["id"]=args.get("new_id") or found["id"]+"_copy"
                if args.get("new_name"): found["name"]=args["new_name"]
                group.append(found); self._write(p); return {"status":"ok","resource":found}
            if name.endswith("_update"):
                found=self._find(group,ref); patch=args.get("patch",{})
                if not isinstance(patch,dict): raise ValueError("PATCH_MUST_BE_OBJECT")
                if "uid" in patch: raise ValueError("UID_IS_IMMUTABLE")
                found.update(patch); self._write(p); return {"status":"ok","resource":found}
            if name.endswith("_create") or name.endswith("_bulk_generate"):
                spec=args.get("spec")
                if name.endswith("_bulk_generate"):
                    prefix=args.get("prefix","item"); names=args.get("materials",[])
                    spec_list=[{"id":f"{prefix}_{m}","name":f"{m} {prefix}","kind":"item"} for m in names]
                else: spec_list=[spec]
                if not all(isinstance(x,dict) for x in spec_list): raise ValueError("SPEC_MUST_BE_OBJECT")
                created=[]
                for value in spec_list:
                    row=copy.deepcopy(value); row.setdefault("uid",kind[:3]+"_"+uuid.uuid4().hex[:12])
                    row.setdefault("id","new_"+uuid.uuid4().hex[:6]); row.setdefault("name",row["id"])
                    if any(x.get("id")==row["id"] for x in group): raise ValueError("DUPLICATE_RESOURCE_ID:"+row["id"])
                    group.append(row); created.append(row)
                self._write(p); return {"status":"ok","created":created}
            if name=="studio_item_mount_plan":
                item=self._find(group,ref); return {"status":"partial","item":item,"note":"Mount plan generation is pending shared Fabric exporter extraction."}
            if name=="studio_resource_analyze": return {"status":"partial","resource_ref":ref,"note":"Resource provenance scan is not connected to the V2.5 resource library yet."}
            if name=="studio_resource_import": raise ValueError("RESOURCE_IMPORT_REQUIRES_APPROVED_ARCHIVE_PIPELINE")
            if name=="studio_resource_bind": raise ValueError("RESOURCE_BINDING_NOT_YET_IMPLEMENTED")
            raise ValueError("TOOL_OPERATION_NOT_IMPLEMENTED:"+name)
    @staticmethod
    def _find(group,ref):
        found=[r for r in group if ref in (r.get("uid"),r.get("id"))]
        if len(found)!=1: raise ValueError("RESOURCE_NOT_FOUND_OR_AMBIGUOUS:"+str(ref))
        return found[0]
    @staticmethod
    def _groups(p):
        return {"items":p["items"],**{k:p["studio"].get(k,[]) for k in ("blocks","mobs","quests","effects","guis")}}
    @staticmethod
    def _edges(p):
        edges=[]
        for item in p["items"]:
            for v in item.get("recipe",[]) or []:
                if isinstance(v,str) and v.startswith("uid://"): edges.append({"from":item.get("uid"),"to":v[6:],"kind":"items","field":"recipe"})
        for k in ("blocks","mobs"):
            for row in p["studio"].get(k,[]):
                if row.get("drop"): edges.append({"from":row.get("uid"),"to":row["drop"],"kind":"items","field":"drop"})
        return edges
    def _is_referenced(self,p,uid):
        return any(e["to"]==uid for e in self._edges(p))
    def _basic_validate(self,p):
        errors=[]
        if not p.get("name"): errors.append("PROJECT_NAME_REQUIRED")
        if not re.fullmatch(r"[a-z0-9_.-]{1,64}",str(p.get("modId",""))): errors.append("INVALID_MOD_ID")
        for kind,rows in self._groups(p).items():
            ids=[r.get("id") for r in rows]
            if len(ids)!=len(set(ids)): errors.append("DUPLICATE_IDS:"+kind)
            for row in rows:
                if not row.get("uid") or not row.get("id") or not row.get("name"): errors.append("MISSING_REQUIRED_FIELDS:"+kind)
        return errors
