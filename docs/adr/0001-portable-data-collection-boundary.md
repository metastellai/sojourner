# 0001: Keep the portable data collection host separate from robot control

Historical proposal. The current offline access and approval boundary is documented in
[passive capture](../docker_data_collection/PASSIVE_CAPTURE.md).

The portable entry packages the fixed production recorder/web profiles through explicitly supplied
external build inputs. Robot boards, factory self-check, robot_app, private SDK/model binaries and
the host Pico/desktop input stack remain external. The repository contains source and examples,
not credentials, device observations, image archives or data.

The Compose contract is a read-write host data bind plus read-only config, SSH and native-input
binds. Data ownership follows the configured host UID/GID. Startup is dependency checking and
data collection standby; Start and B remain explicit operator operations. SDK/Mink is excluded from the
default path even though the preserved explanatory PNG also illustrates that historical branch.

This boundary permits source review and isolated filesystem tests without a robot. It does not
claim a bare-machine installation or SDK v0.4.1 ABI qualification. See the
[usage guide](../docker_data_collection/README.md) and
[dependency matrix](../docker_data_collection/DEPENDENCIES.md).
