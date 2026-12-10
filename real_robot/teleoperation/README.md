# Factory teleoperation

- `pico_b_split/` holds the source hook and derived-build recipe. Supply the pinned binary from the installed vendor release. The hook sends the real B event to the recorder and masks B before robot payload generation.
- `p6000_tools/` holds the lift initialization and CC tool source. Build the C++ utilities in the matching vendor environment. CC credentials stay in their configured host paths.
- `lifter_auto_ready.py` is the deployed watcher source. Field execution and installation require the hardware approval process.
