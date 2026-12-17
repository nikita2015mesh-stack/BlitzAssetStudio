from unittest.mock import Mock
import unittest

from blitz_asset_studio.desktop import Studio, Tank


class RowMenuTests(unittest.TestCase):
    def test_tank_card_and_scene_file_actions(self):
        studio = Mock(future=None)
        studio.tr = str
        tank = Mock(spec=Tank)
        scene = Mock(category="tanks", format="sc2")
        studio.listed = [tank, scene]
        studio.file_for_row.return_value = scene
        studio.tree.selection.return_value = ()
        studio.selected_rows.return_value = [tank]
        studio.packed_paths.return_value = ["scene.dvpl"]
        actions = {}
        studio.row_menu.add_command.side_effect = lambda label, command: actions.update({label: command})

        Studio.show_row_menu(studio, "0", 0, 0)
        self.assertEqual(list(actions), [
            "Открыть в Blender…", "Анимация в Blender…", "Просмотр карточки танка",
            "Управление танком", "Распаковать…", "Открыть папку ресурса",
        ])
        actions["Просмотр карточки танка"]()
        studio.preview_asset.assert_called_once_with(tank)
        actions["Анимация в Blender…"]()
        studio.open_motion.assert_called_once_with(tank)

        actions.clear()
        Studio.show_row_menu(studio, "1", 0, 0)
        self.assertIn("Предварительный просмотр", actions)
        self.assertIn("Сохранить сцену .blend…", actions)
        self.assertNotIn("Просмотр карточки танка", actions)
