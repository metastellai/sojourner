import unittest
from copy import deepcopy
from cruzr_native_controller_policy import inspect_controllers, NATIVE_CLASS, EXPECTED_JOINTS
from trajectory import ARMS, BODY


def controller(name, kind, state, joints):
    return {'name': name, 'type': kind, 'state': state, 'claimed_resources': [
        {'hardware_interface': 'rosa_control::hardware_interface::MultimodeJointInterface', 'resources': list(joints)}]}


class TypedControllerOwnership(unittest.TestCase):
    def test_policy_resources_match_the_canonical_action_contract(self):
        self.assertEqual(EXPECTED_JOINTS, set(ARMS+BODY))

    def rows(self):
        return [controller('manipulation_controller', NATIVE_CLASS, 'running', ARMS+BODY),
                controller('chassis_controller', 'Chassis', 'running', ['driving_wheel_left_joint']),
                controller('sdk_controller', 'sdk_controller::StandardSdkController', 'stopped', ARMS+BODY),
                controller('vla_sdk_controller', 'sdk_controller::StandardSdkController', 'initialized', ARMS+BODY)]

    def test_native_with_inactive_factory_sdk_instances_and_independent_chassis(self):
        result = inspect_controllers(self.rows())
        self.assertTrue(result['verified'], result)
        self.assertEqual(set(result['standard_sdk_instances']), {'sdk_controller', 'vla_sdk_controller'})

    def test_absent_sdk_plugins_do_not_prevent_native_operation(self):
        self.assertTrue(inspect_controllers(self.rows()[:2])['verified'])

    def test_renaming_standard_sdk_cannot_bypass_ownership(self):
        rows = self.rows()
        rows.append(controller('custom_policy', 'sdk_controller::StandardSdkController', 'running', []))
        self.assertFalse(inspect_controllers(rows)['verified'])
        rows[0]['type'] = 'sdk_controller::StandardSdkController'
        self.assertFalse(inspect_controllers(rows)['verified'])

    def test_generic_other_running_writer_is_rejected_even_without_sdk_name(self):
        rows = self.rows()
        rows.append(controller('new_forward_controller', 'AnotherController', 'running', [ARMS[0]]))
        self.assertFalse(inspect_controllers(rows)['verified'])
        rows[-1]['state'] = 'unknown'
        self.assertFalse(inspect_controllers(rows)['verified'])

    def test_missing_duplicate_or_wrong_native_resources_fail_closed(self):
        for rows in [[], self.rows()+[self.rows()[0]], self.rows()[1:]]:
            self.assertFalse(inspect_controllers(rows)['verified'])
        rows = self.rows()
        rows[0]['claimed_resources'][0]['resources'].pop()
        self.assertFalse(inspect_controllers(rows)['verified'])

    def test_all_standard_sdk_aliases_must_be_positively_inactive(self):
        for state in ['running', 'starting', 'unknown', 'error']:
            rows = self.rows()
            rows[3]['state'] = state
            self.assertFalse(inspect_controllers(rows)['verified'])
