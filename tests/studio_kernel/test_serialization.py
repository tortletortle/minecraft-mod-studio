import unittest
from jsonschema import Draft202012Validator

from studio_kernel import (
    load_schema,
    ObjectRegistry,
    ObjectRelation,
    ObjectRelationType,
    ObjectSource,
    ObjectSourceType,
    ProjectObject,
    dumps,
    loads,
)
from studio_kernel.validation import ContractValidationError, validate_object_registry


def make_object(object_id, kind="entity"):
    return ProjectObject(
        object_id=object_id,
        project_id="project-main",
        kind=kind,
        schema_version="1.0.0",
        object_revision=2,
        source=ObjectSource(ObjectSourceType.IMPORTED, "import://example/mod.jar"),
        localized_name={"en-US": object_id, "zh-CN": "导入对象"},
        properties={"maxStackSize": 16, "custom": {"enabled": True}},
        created_at="2026-12-03T00:00:00+00:00",
        updated_at="2026-12-03T00:00:00+00:00",
    )


class ObjectSerializationTests(unittest.TestCase):
    def test_all_bundled_json_schemas_are_valid_draft_2020_12(self):
        schema_names = (
            "project_object",
            "object_relation",
            "capability_manifest",
            "capability_call",
            "capability_result",
        )
        for name in schema_names:
            with self.subTest(schema=name):
                Draft202012Validator.check_schema(load_schema(name))

    def test_project_object_round_trip_preserves_localized_names_and_source(self):
        original = make_object("entity-void-scout")
        self.assertEqual(loads(dumps(original), ProjectObject), original)

    def test_object_relation_round_trip(self):
        original = ObjectRelation(
            "entity-void-scout", "asset-void-scout", ObjectRelationType.REFERENCES
        )
        self.assertEqual(loads(dumps(original), ObjectRelation), original)

    def test_registry_round_trip(self):
        original = ObjectRegistry(
            project_id="project-main",
            objects=(make_object("entity-void-scout"), make_object("asset-void-scout", "asset")),
            relations=(
                ObjectRelation(
                    "entity-void-scout",
                    "asset-void-scout",
                    ObjectRelationType.REFERENCES,
                ),
            ),
        )
        self.assertEqual(loads(dumps(original), ObjectRegistry), original)

    def test_registry_deserialization_rejects_duplicate_ids(self):
        payload = {
            "projectId": "project-main",
            "objects": [
                {
                    "objectId": "entity-void-scout",
                    "projectId": "project-main",
                    "kind": "entity",
                    "schemaVersion": "1.0.0",
                    "objectRevision": 1,
                    "source": {"type": "user_created"},
                    "localizedName": {"en-US": "Void Scout"},
                },
                {
                    "objectId": "entity-void-scout",
                    "projectId": "project-main",
                    "kind": "entity",
                    "schemaVersion": "1.0.0",
                    "objectRevision": 2,
                    "source": {"type": "imported"},
                    "localizedName": {"en-US": "Imported Void Scout"},
                },
            ],
            "relations": [],
        }
        with self.assertRaisesRegex(ContractValidationError, "duplicate objectId"):
            validate_object_registry(payload)


if __name__ == "__main__":
    unittest.main()
