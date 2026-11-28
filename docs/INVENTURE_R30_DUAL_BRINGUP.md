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

## Orange Pi field record, 2026-11-28

The operator's installation log records host installer revisions 37e91a9, cb001e9 and 604c410 in order. The last installation reached Ready with /dev/ttyS5 at 750000 baud. The 47434e0 worktree was downloaded separately and its two offline checks completed on the Orange Pi. The operator previously reported successful 280 mm/s XY motion trials. This record applies that result to XY travel only.

| Check on the Orange Pi | Recorded result |
| --- | --- |
| Proposed config loaded in a temporary copy | Two logical extruders, one physical E, 960 steps/mm, queue detached at load |
| E pin assignment in the loaded copy | PB9 STEP, PE8 DIR, PE10 ENABLE |
| Saved pad measurement | Run 4eed5e30be704a6ca57440e1e7f27b44 at 100 °C, SHA-256 23e7455115071b3f8500d94f658a8c87e40c25aee8abd6dff0b4ac6848b1d157 |
| T1 relative to T0 | Carriage shift X −10.950 mm, Y +0.451562 mm. T1 sits 1.635287 mm lower |
| T0 reseating | X 0, Y 0, Z +0.019950 mm |
| Offset arithmetic | 96 forward/reverse test cases passed |

Reuse this measurement and the existing P04 selector and P08 tool-change logic for the R30 integration. A repeat pad measurement or another run of the same two validators is unnecessary for this hardware/configuration revision. The outstanding implementation is the change from the accepted R30 Home coordinate frame to the selector route and binding the shared E queue to the selected tool after successful completion. The 47434e0 checks did not open the serial port or exercise the physical selector or extrusion. A complete change and print on R30 still require physical qualification.
