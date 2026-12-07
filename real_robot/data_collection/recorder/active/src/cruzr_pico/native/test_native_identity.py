import unittest
from verify_native_identity import expected_files, compare, MODEL, REQUIRED


class NativeIdentity(unittest.TestCase):
    def identity(self):
        return {'schema': 'cruzr_native_execution_identity_v1', 'controller': 'manipulation_controller',
                'model_sha256': MODEL, 'files': {p: 'a'*64 for p in REQUIRED}}

    def test_native_check_does_not_require_sdk_controller_library(self):
        value = self.identity()
        expected = expected_files(value)
        self.assertFalse(any('/sdk_controller/' in p for p in expected))
        compare(expected, '\n'.join(h+'  '+p for p, h in expected.items()))
        value['files']['/opt/walker/sdk_controller/lib/libsdk_controller.so'] = 'b'*64
        with self.assertRaises(RuntimeError):
            expected_files(value)

    def test_missing_changed_extra_or_duplicate_actual_file_fails(self):
        expected = expected_files(self.identity())
        lines = [h+'  '+p for p, h in expected.items()]
        for output in ['\n'.join(lines[:-1]), '\n'.join(lines).replace('a'*64, 'b'*64, 1),
                       '\n'.join(lines+[lines[0]]), '\n'.join(lines+['b'*64+'  /extra'])]:
            with self.assertRaises(RuntimeError):
                compare(expected, output)

    def test_model_and_required_native_files_cannot_be_relaxed(self):
        for change in [('model_sha256', 'b'*64), ('controller', 'sdk_controller'), ('files', {})]:
            value = self.identity()
            value[change[0]] = change[1]
            with self.assertRaises(RuntimeError):
                expected_files(value)


if __name__ == '__main__':
    unittest.main()
