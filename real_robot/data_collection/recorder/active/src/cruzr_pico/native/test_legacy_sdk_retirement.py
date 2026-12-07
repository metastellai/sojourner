import unittest
from retire_legacy_sdk_entries import retire, MARKER


class LegacyRetirement(unittest.TestCase):
    def test_execute_rejects_before_import_and_preserves_offline_helpers(self):
        source = 'def offline(x):\n    return x+1\n\ndef execute(args):\n    import no_ros_here\n    args.write()\n'
        patched = retire(source, 'execute')
        scope = {}
        exec(patched, scope)
        self.assertEqual(scope['offline'](2), 3)
        with self.assertRaisesRegex(RuntimeError, MARKER):
            scope['execute'](None)
        self.assertEqual(retire(patched, 'execute'), patched)

    def test_unknown_function_is_not_blindly_modified(self):
        with self.assertRaises(ValueError):
            retire('def other():\n    pass\n', 'execute')
