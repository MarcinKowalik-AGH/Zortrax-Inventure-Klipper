# Inventure R30 dual-print bring-up

Use the physically accepted R30-Z-UART-R2 firmware and the 604c410 host as the baseline. The current application already gates native writes to PB9 STEP, PE8 DIR and PE10 ENABLE. Native extrusion should be driven by Klipper's E queue. The two cassette feeders retain their own MCU transport control.

## Offline checks

- `ci/check_inventure_dual_config_r30.py` evaluates a temporary dual-extruder config using the actual R30 Klipper loader. It verifies the two heater channels, one shared E stepper at 960 steps/mm and a detached E queue at startup. It does not run the Klipper reactor or install configuration.
- `ci/check_inventure_dual_offsets_r30.py` recalculates the XYZ tool change from the saved T0/T1/T0 pad record. It validates signs and STEP rounding. It reads either the Fluidd configuration backup ZIP or the standalone pad JSON.
- The P08 reference host passed 44 scenarios with the R30 MCU dictionary in file-output mode. The reference fixture uses an obsolete ADC subscriber interface, so those results do not establish compatibility of the complete P08 startup path with the current R30 host.

```sh
python3 ci/check_inventure_dual_config_r30.py /path/to/r30-runtime /path/to/config
python3 ci/check_inventure_dual_offsets_r30.py /path/to/r30-runtime /path/to/config-backup.zip
```

## Integration boundary

The R30 Home attaches the native XY frame using measured switch release travel. The older P04 mechanical selector takes a P03 native reference and a legacy compensated service frame. The current service route has a different coordinate origin than the print envelope. Importing the legacy selector config as-is can address points outside the current XY envelope or encounter the shared enable handoff. Transfer the verified selector route with explicit reference conversion, require the R30 Home result and the same saved pad revision before binding E, and preserve the previously accepted Home flow. The tray/contact checks and physical restart behavior remain part of the qualification. Before publishing an installable configuration, exercise interrupted selection and verify that an error cannot leave E bound to the wrong physical nozzle.

This branch contains bring-up checks, not a release enabling dual-material printing.
