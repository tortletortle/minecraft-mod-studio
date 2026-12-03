import json, os, tempfile, unittest
from pathlib import Path
from studio_store import StudioStore

class StudioStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"project.json"
        self.store=StudioStore(str(self.path))
    def tearDown(self): self.tmp.cleanup()
    def test_create_and_reload_project(self):
        result=self.store.dispatch("platform","studio_project_create",{"name":"Test Mod","mod_id":"test_mod"})
        self.assertEqual(result["status"],"ok")
        self.assertTrue(self.path.exists())
        self.assertEqual(json.loads(self.path.read_text())["modId"],"test_mod")
    def test_item_crud_and_uid_immutable(self):
        self.store.dispatch("platform","studio_project_create",{})
        created=self.store.dispatch("items","studio_item_create",{"spec":{"id":"copper_ingot","name":"Copper Ingot","kind":"item"}})["created"][0]
        self.assertTrue(created["uid"])
        self.store.dispatch("items","studio_item_update",{"ref":created["uid"],"patch":{"name":"Copper"}})
        with self.assertRaisesRegex(ValueError,"UID_IS_IMMUTABLE"):
            self.store.dispatch("items","studio_item_update",{"ref":created["uid"],"patch":{"uid":"changed"}})
        self.assertEqual(self.store.dispatch("items","studio_item_get",{"ref":created["uid"]})["resource"]["name"],"Copper")
    def test_duplicate_ids_rejected(self):
        self.store.dispatch("platform","studio_project_create",{})
        self.store.dispatch("items","studio_item_create",{"spec":{"id":"same","name":"One"}})
        with self.assertRaisesRegex(ValueError,"DUPLICATE_RESOURCE_ID"):
            self.store.dispatch("items","studio_item_create",{"spec":{"id":"same","name":"Two"}})
    def test_delete_referenced_item_blocked(self):
        self.store.dispatch("platform","studio_project_create",{})
        p=self.store._project()
        target={"uid":"itm_target","id":"target","name":"Target"}
        source={"uid":"itm_source","id":"source","name":"Source","recipe":["uid://itm_target"]}
        p["items"].extend([target,source]); self.store._write(p)
        with self.assertRaisesRegex(ValueError,"RESOURCE_STILL_REFERENCED"):
            self.store.dispatch("items","studio_item_delete",{"ref":"itm_target"})
    def test_snapshot_created(self):
        self.store.dispatch("platform","studio_project_create",{})
        result=self.store.dispatch("platform","studio_project_snapshot",{"label":"before-edit"})
        self.assertTrue(Path(result["snapshot"]).is_file())
    def test_validation_reports_duplicate_or_bad_modid(self):
        self.store.dispatch("platform","studio_project_create",{"mod_id":"BAD ID"})
        result=self.store.dispatch("validate","studio_validate",{"scope":"all"})
        self.assertIn("INVALID_MOD_ID",result["errors"])

if __name__=="__main__": unittest.main()
