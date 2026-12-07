# uv data collection entry point

Add a packaged `sojourner-data-collection` CLI managed by the repository uv project and Justfile.
Keep the existing Docker deployment available. The new default deployment runs the fixed
production Python recorder/web on the Linux host, not through Docker Compose. ROS Humble,
Python 3.10 native extensions, fixed private source/model inputs, host Pico/desktop and robot
services remain external. uv does not install or qualify the vendor ABI.

Commands initialize external state, check dependencies, run a foreground supervisor, inspect
status, stop only its verified owned process, and run explicit isolated fixtures. No command
performs robot Start, SDK switching, motion, fault clearing or vendor installation. Runtime
configuration, SSH material, process identities and data remain outside the package/wheel.

CI uses mocks and local subprocess fixtures. Linux ROS tests must use explicit synthetic input
and an isolated no-network environment. No production host service is enabled. Publish normally
as Hugh53 on a `feature/` branch without AI co-author attribution; independent review before merge.
