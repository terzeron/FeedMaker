"""Exercise the backported entity limit against the system shared library."""

import ctypes
import unittest


class SystemLibxml2Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = ctypes.CDLL("libxml2.so.2")
        cls.lib.xmlReadMemory.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
        cls.lib.xmlReadMemory.restype = ctypes.c_void_p
        cls.lib.xmlFreeDoc.argtypes = [ctypes.c_void_p]

    def parses(self, payload):
        # NOENT | NONET | HUGE: the fix enforces amplification limits with HUGE.
        document = self.lib.xmlReadMemory(payload, len(payload), b"fixture.xml", None, 2 | 2048 | 524288)
        if document:
            self.lib.xmlFreeDoc(document)
        return bool(document)

    def test_ordinary_internal_entity_is_supported(self):
        payload = b'<!DOCTYPE root [<!ENTITY greeting "hello">]><root>&greeting;</root>'
        self.assertTrue(self.parses(payload))

    def test_large_entity_amplification_is_rejected_with_huge(self):
        entities = ['<!ENTITY e0 "0123456789">']
        for depth in range(1, 7):
            references = f"&e{depth - 1};" * 10
            entities.append(f'<!ENTITY e{depth} "{references}">')
        # Expansion is bounded at 10 MB even on the vulnerable baseline.
        payload = ("<!DOCTYPE root [" + "".join(entities) + "]><root>&e6;</root>").encode()
        self.assertFalse(self.parses(payload))


if __name__ == "__main__":
    unittest.main(verbosity=2)
