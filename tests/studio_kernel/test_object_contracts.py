import unittest

from studio_kernel import (
    ObjectRegistry,
    ObjectRelation,
    ObjectRelationType,
    ObjectSource,
    ObjectSourceType,
    ProjectObject,
    ProjectIR,
    ProjectType,
    validate_object_id,
    validate_object_relation,
    validate_project_object,
)
from studio_kernel.validation import ContractValidationError


def make_object(object_id="entity-void-scout", project_id="project-main"):
    return ProjectObject(
        object_id=object_id,
        project_id=project_id,
        kind="entity",
        schema_version="1.0.0",
        object_revision=1,
        source=ObjectSource(ObjectSourceType.USER_CREATED),
        localized_name={"en-US": "Void Scout", "zh-CN": "虚空斥候"},
    )


class ObjectIdentityTests(unittest.TestCase):
    def test_valid_object_id_is_accepted(self):
        self.assertEqual(validate_object_id("entity-void-scout"), "entity-void-scout")
        self.assertEqual(validate_object_id("iron_key.v2"), "iron_key.v2")

    def test_invalid_object_ids_are_rejected(self):
        for value in ("Entity Void Scout", "entity/void", "entity-", "UPPERCASE", "../entity"):
            with self.subTest(value=value):
                with self.assertRaises((ValueError, ContractValidationError)):
                    validate_object_id(value)

    def test_project_object_rejects_invalid_object_id(self):
        with self.assertRaises(ValueError):
            make_object(object_id="invalid object id")

    def test_project_type_enum_contains_four_project_types(self):
        self.assertEqual(
            {item.value for item in ProjectType},
            {"ModProject", "ResourceProject", "AdventureProject", "ModpackProject"},
        )

    def test_project_object_schema_rejects_invalid_object_id(self):
        payload = {
            "objectId": "bad/id",
            "projectId": "project-main",
            "kind": "entity",
            "schemaVersion": "1.0.0",
            "objectRevision": 1,
            "source": {"type": "user_created"},
            "localizedName": {"en-US": "Void Scout"},
        }
        with self.assertRaises(ContractValidationError):
            validate_project_object(payload)


class ObjectRelationshipTests(unittest.TestCase):
    def test_all_project_ir_relationship_types_are_valid(self):
        values = {
            "owns", "references", "depends_on", "derived_from", "overrides",
            "implements", "located_at", "drop_item", "recipe_input", "recipe_output",
            "quest_target", "quest_reward", "quest_objective", "npc_dialogue",
            "uses_model", "uses_texture", "uses_animation", "uses_sound",
            "uses_behavior", "uses_mechanic", "contains", "item_effect_link",
            "item_recipe", "item_gui_link",
        }
        self.assertEqual({item.value for item in ObjectRelationType}, values)
        for relation_type in ObjectRelationType:
            relation = ObjectRelation("entity-a", "asset-a", relation_type)
            validate_object_relation({
                "sourceObjectId": relation.source_object_id,
                "targetObjectId": relation.target_object_id,
                "relationType": relation.relation_type.value,
            })

    def test_unknown_relationship_type_is_rejected(self):
        with self.assertRaises(ValueError):
            ObjectRelationType("not_a_relation")

    def test_relationship_schema_rejects_unknown_relationship_type(self):
        with self.assertRaises(ContractValidationError):
            validate_object_relation({
                "sourceObjectId": "entity-a",
                "targetObjectId": "asset-a",
                "relationType": "not_a_relation",
            })


class ObjectRegistryTests(unittest.TestCase):
    def test_duplicate_object_id_in_same_project_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate objectId"):
            ObjectRegistry(
                project_id="project-main",
                objects=(make_object(), make_object()),
            )

    def test_object_from_another_project_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "belong to the registry project"):
            ObjectRegistry(
                project_id="project-main",
                objects=(make_object(project_id="project-other"),),
            )

    def test_registry_rejects_dangling_relations(self):
        with self.assertRaisesRegex(ValueError, "relations must reference"):
            ObjectRegistry(
                project_id="project-main",
                objects=(make_object(),),
                relations=(ObjectRelation("entity-void-scout", "asset-missing", ObjectRelationType.REFERENCES),),
            )

    def test_project_ir_binds_metadata_to_object_registry(self):
        registry = ObjectRegistry(project_id="project-main", objects=(make_object(),))
        project = ProjectIR(
            project_id="project-main",
            project_type=ProjectType.MOD_PROJECT,
            schema_version="1.0.0",
            revision=1,
            name="Test Mod",
            target={"minecraftVersion": "26.2"},
            object_registry=registry,
        )
        self.assertEqual("project-main", project.object_registry.project_id)
        with self.assertRaises(ValueError):
            ProjectIR(
                project_id="project-other",
                project_type=ProjectType.MOD_PROJECT,
                schema_version="1.0.0",
                revision=1,
                name="Wrong",
                target={"minecraftVersion": "26.2"},
                object_registry=registry,
            )


if __name__ == "__main__":
    unittest.main()
