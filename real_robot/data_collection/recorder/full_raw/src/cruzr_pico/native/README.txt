CRUZR native manipulation adapter — 2026-11-12

Execution controller: manipulation_controller. No automatic controller changes,
SDK fallback, custom IK, homing, measured-state reseeding or body-reference changes.
Native teleop remains the factory Pico path protected by the native input lease.

Replay/pi05 preparation uses /mc/action/outline_sdk_play (robot=utars, loop_num=1).
The SDK in this action's name is a vendor API name, not sdk_controller.
The existing native robot_app owns its Robot/components; the adapter never creates
another Robot or publishes component/motor commands. MetaMove is unsuitable for
faithful replay because the installed implementation may stretch durations.
Factory MotionData Load/Save was checked in private network/IPC namespaces;
real dispatch timing, initial continuity and cancellation remain unaccepted.

LIVE EXECUTION IS DISABLED in motion_contract.json. Do not simply flip that flag.
On-site acceptance must verify native task termination, idle status for both action
servers, unchanged body commands, first-target continuity, actual timestamp/velocity
behavior, own-goal cancellation and stationary hold. Keep controller unchanged.
A missing status message is unknown, not proof of idle. Do not cancel unknown goals.

P6000 formal root: /home/ubuntu/miaoyi/cruzr_native_manipulation
PC1 formal root: /home/walker/cruzr_native_manipulation
Preparation examples (run on P6000, not the Mac):
  python3 native_execute.py inspect --output /tmp/native_snapshot.json
  python3 native_execute.py replay --source /tmp/named_records.jsonl \
    --snapshot /tmp/native_snapshot.json --output /tmp/native_plan.json
  python3 native_execute.py pi05 --source /tmp/denormalized_chunk.json \
    --snapshot /tmp/native_snapshot.json --output /tmp/native_policy_plan.json
No --execute is necessary to inspect or prepare. It currently rejects before goals.

export_records.py reads a FINISHED blackbox session using the existing ROS/custom
message Python environment. Supply --session, --from-s, --to-s, --output. It preserves
original command-header timestamps, rejects observed gaps and sessions containing
SDK commands, and reports the asynchronous causal left/right merge explicitly.
It does not modify raw recordings or assert all original messages were captured.
The replay's first row must already match the last published native arm target;
there is no automatic move to the recording's initial pose.

The arm-only path supports 14 named joints in radians. The full22 preparation
path accepts all 20 upper-body joints plus left_gripper/right_gripper, with units
{"joint_positions":"rad","gripper_positions":"m"}. Every one of the six body
channels is checked against the original/current held command; body movement is
rejected. The existing native body targets remain in place. Full22 uses native
nine-value grip frames with unchanged published velocity/force/current profiles;
no initialization, reset, homing, mode change or guessed profile is allowed.
A fresh published GripCmd reference and PGC-140-50 error_code==0 feedback (init_state/homed are unassigned and ignored)
are required for preparation. Measured grip position is never used as a target,
including when an object prevents the gripper reaching its requested position.
Full22 player plans are PREPARATION ONLY: the worker explicitly rejects them
before goals until native grip handoff/timing/cancellation is implemented and
accepted. Changing a JSON acceptance flag does not bypass that rejection.
Checkpoint-specific transforms/denormalization still require the selected model.
All policy paths require explicit names, absolute_joint_positions, normalized=false,
period_s, checkpoint_id and observation_id. Never feed normalized network tensors.

Worker checks fresh published commands, encoder tracking, motor errors/current
finiteness, original body reference, exclusive source and both native action servers.
It does not claim new current thresholds replace vendor hardware protections.
Pending intent is durable before submission. Cancel ACK, lease expiry, client exit
or killing a worker never proves the native goal stopped. Only matching terminal
result plus fresh stationary command hold and confirmed worker exit clears intent.

Tests: stdlib unittest discovery; Linux pidfd tests require Linux.
Synthetic ROS action test_action_isolated.py MUST use ROS_DOMAIN_ID=193; never run
its fake commands/servers on the hardware domain. Factory codec fixture under
ops/native_adapter_20261112/protocol_probe additionally requires private namespaces.

Development policy (2026-11-12): all new live teleop, replay and policy work uses
manipulation_controller. SDK startup/enable/heartbeat, old service installation
and old desktop installation are disabled for every project workflow. Changing
JSON or environment flags cannot reactivate StandardSdkController execution. Status and stop remain available. Missing or
corrupt policy never restores the SDK default. Known historical OpenPI SDK
execution functions are retired before creating publishers or switching modes;
their offline preparation functions remain available. Never remove factory SDK
libraries as part of ordinary native development. Never remove exclusive-owner
checks merely to hide an unexpected SDK publisher. Investigate the stray source.

Native monitor integrity check (2026-11-13): the native service uses this
directory's verify_native_identity.py and native_identity.json. It pins the
native controller, player/motion interface, factory IK, plugin declaration and
transmission mapping without requiring the retired SDK project or its controller
library. Factory boot configuration still registers sdk_controller/vla_sdk_controller
as only_load; removing that factory package is not part of this change.

StandardSdkController handling (2026-11-13): native monitoring verifies the actual
ManipulationController plugin type and all 20 upper-body command resources. Any
running/noninactive SDK plugin is rejected under any alias. Another controller
claiming those command resources is also rejected; chassis/sensor controllers
remain independent. Factory SDK/VLA registrations stay installed and inactive.
There is no hot plugin unload, duplicate ManipulationController alias, SDK fallback
or automatic controller switching. `native_execute.py capabilities --output ...`
shows the deployed routes and remaining acceptance limits without robot access.

Release installation must use deploy_files.install_bundle (or preserve equivalent
hash/mode verification). manifest.file_modes pins start_input_backend.bash=0755.
Bare write_bytes+rename loses executable permissions and can break the next backend
restart even while its current process keeps running. The installer validates all
release hashes before writing, publishes the manifest last, preserves other existing
modes and restores replaced files on failure. SDK components are not uninstalled.

PGC-140-50 GripCmd mode=0; vel is 0–100 percent, with 0 using firmware default speed; force is 0–100 N. init/homing/reset are unsupported.
