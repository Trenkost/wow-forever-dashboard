import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))

import classify  # noqa: E402

XML = """<?xml version="1.0" encoding="UTF-8"?><wowhead><item id="19019"><name><![CDATA[Thunderfury]]></name>
<level>80</level><quality id="5">Legendary</quality><class id="2"><![CDATA[Weapons]]></class>
<subclass id="7"><![CDATA[One-Handed Swords]]></subclass><icon displayId="1">inv_sword_39</icon></item></wowhead>"""


class ClassifyTest(unittest.TestCase):
    def test_wowhead_xml_maps_class_id_to_blizzard_name(self):
        self.assertEqual(classify.from_wowhead_xml(XML), ("Weapon", "One-Handed Swords"))
        self.assertIsNone(classify.from_wowhead_xml("<wowhead><error>Item not found!</error></wowhead>"))

    def test_lookup_prefers_blizzard_then_wowhead(self):
        bliz = lambda i: {"item_class": {"name": "Miscellaneous"}, "item_subclass": {"name": "Junk"}} if i == 1 else None  # noqa: E731
        http = lambda url, timeout=30: (XML.encode(), {})  # noqa: E731
        self.assertEqual(classify.lookup(1, bliz, http), (("Miscellaneous", "Junk"), "b"))
        self.assertEqual(classify.lookup(2, bliz, http), (("Weapon", "One-Handed Swords"), "w"))

        def boom(*a, **k):
            raise OSError("down")
        self.assertEqual(classify.lookup(3, bliz, boom), (None, ""))


if __name__ == "__main__":
    unittest.main()
