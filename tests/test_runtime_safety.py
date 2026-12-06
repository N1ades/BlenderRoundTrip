import importlib.util
from pathlib import Path
import struct
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
FT_DIR = ROOT / "Editor" / "Blender" / "FTToolkit"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class OscCodecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.osc = load_module("nyades_test_osc", FT_DIR / "osc.py")

    def test_roundtrip_all_types_and_utf8(self):
        cases = [
            ("/avatar/parameters/FT/JawOpen", 0.75),
            ("/avatar/parameters/IntParam", 42),
            ("/avatar/parameters/BoolTrue", True),
            ("/avatar/parameters/BoolFalse", False),
            ("/nyades/ft/frame", '{"name":"顔","value":1}'),
        ]
        for addr, val in cases:
            pkt = self.osc.encode(addr, val)
            decoded = self.osc.decode(pkt)
            self.assertEqual(len(decoded), 1)
            out_addr, out_args = decoded[0]
            self.assertEqual(out_addr, addr)
            if isinstance(val, float):
                self.assertAlmostEqual(out_args[0], val, places=5)
            else:
                self.assertEqual(out_args[0], val)

    def test_nested_bundle(self):
        m1 = self.osc.encode("/a", 1)
        m2 = self.osc.encode("/b", "ok")
        bundle = b"#bundle\0" + b"\0" * 8 + struct.pack(">i", len(m1)) + m1 + struct.pack(">i", len(m2)) + m2
        self.assertEqual(self.osc.decode(bundle), [("/a", [1]), ("/b", ["ok"])])

    def test_rejects_invalid_address_and_malformed_packets(self):
        for bad in ("", "no_leading_slash", "/bad\0addr"):
            with self.assertRaises(ValueError):
                self.osc.encode(bad, 1.0)
        for bad_pkt in (b"", b"not_osc", b"/ok\0,i\0\0\x01"):
            with self.assertRaises(ValueError):
                self.osc.decode(bad_pkt)


class LivePreviewResilienceTests(unittest.TestCase):
    def test_deleted_object_during_timeout_does_not_stop_receiver(self):
        # Provide minimal fake bpy module so live_preview.py can be unit-tested outside Blender.
        fake_bpy = types.ModuleType("bpy")
        fake_handlers = types.ModuleType("bpy.app.handlers")
        fake_handlers.persistent = lambda fn: fn
        fake_handlers.load_pre = []
        fake_handlers.undo_pre = []
        fake_handlers.save_pre = []
        fake_handlers.save_post = []
        fake_timers = types.SimpleNamespace(
            register=lambda *a, **k: None,
            is_registered=lambda *a, **k: False,
            unregister=lambda *a, **k: None,
        )
        fake_bpy.app = types.SimpleNamespace(handlers=fake_handlers, timers=fake_timers)
        fake_bpy.context = types.SimpleNamespace(window_manager=types.SimpleNamespace(windows=[]))

        pkg = types.ModuleType("ft_pkg_test")
        pkg.__path__ = [str(FT_DIR)]
        old_mods = {k: sys.modules.get(k) for k in ("bpy", "bpy.app", "bpy.app.handlers", "ft_pkg_test", "ft_pkg_test.osc", "ft_pkg_test.live_preview")}
        try:
            sys.modules["bpy"] = fake_bpy
            sys.modules["bpy.app"] = fake_bpy.app
            sys.modules["bpy.app.handlers"] = fake_handlers
            sys.modules["ft_pkg_test"] = pkg
            load_module("ft_pkg_test.osc", FT_DIR / "osc.py")
            lp = load_module("ft_pkg_test.live_preview", FT_DIR / "live_preview.py")

            class FakeSocket:
                def recvfrom(self, _):
                    raise BlockingIOError()
                def close(self):
                    pass

            class DeadObject:
                @property
                def mode(self):
                    raise ReferenceError("StructRNA of type Object has been removed")

            rec = lp.Receiver()
            rec.socket = FakeSocket()
            rec.scene = types.SimpleNamespace(
                nyades_ft_toolkit=types.SimpleNamespace(live_fps=60, live_status="")
            )
            rec.latest[12345] = (object(), 1.0, 0.0, DeadObject())
            rec.saved[12345] = (object(), 0.0, 0.0, 1.0, False)

            rec.tick()
            self.assertTrue(rec.running, "Receiver must stay running after ReferenceError on deleted object")
            self.assertNotIn(12345, rec.latest)
            self.assertNotIn(12345, rec.saved)
        finally:
            for k, v in old_mods.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

    def test_roundtrip_bsdf_lookup_is_locale_independent(self):
        src = (ROOT / "Editor" / "Blender" / "roundtrip.py").read_text(encoding="utf-8")
        self.assertIn('node.type == "BSDF_PRINCIPLED"', src)
        self.assertNotIn('.nodes.get("Principled BSDF")', src)


if __name__ == "__main__":
    unittest.main()
