# Restore W2 hot retract and wipe before OEM alignment Z measurement

Target: the recovered W2 / W3 runtime from b58c5f86a8f23ede98bf53063dcbdc5eb2c74938,
or that runtime with ce613d0b06b65cc41fb14ede09ebee8c7ec0d065 applied.
MCU: RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-1c63bad76aaf;
750000 baud, /dev/ttyS2 (W3) or /dev/ttyS5 (W2).

The recovered W2 FULL calibration record (run 3347e1e3efc5440381b6ab11fbe4c23e)
records 5 mm of hot retract per tool at 1.6 mm/s, and 4800 confirmed E steps
per tool. Reuse its original NozzleXYZProgram._home_pad, _pick and _prepare_hot
without running any PAD measurement or save. Temperatures come from the active
OEM alignment material targets. The existing XY session cannot extrude before
the selected tool's Z measurement. Therefore end the hot PAD preparation
session at PE12 and obtain a fresh reference in the original XY session. This
is a new host orchestration, not a claim that the complete combined sequence
was previously physically tested. The existing probe-temperature wipe remains
immediately before each Z measurement; no E or thermal wait follows that wipe
before the probe. Two 5 mm preparation retracts are debited from the original
25 mm material-preparation retracts (20 mm remain in the XY session). No change
to total nominal retraction, refill, purge, pattern, probe geometry, temperatures
of the XY wizard, or calibration storage. No changes to the separate PAD,
leveling, mesh, home, tool-change, cassette, spool or other menu procedures.

Install as klipper, with no active procedure, both heaters off and below 50 C:
```sh
sudo -v
python3 tools/w2-recovery/alignment-preparation/apply.py --apply
```

Only two host source files are installed, with checksum validation and backups.
The installer verifies the exact MCU, the UART, Ready and the saved calibration
before/after restart; it rolls back both host files on installation failure.
It neither flashes the MCU nor updates configuration files or calibration.
Do not reset or discard calibration to make the installation pass.
A normal operator-confirmed future calibration SAVE is unchanged.

## 2026-12-26 software verification

* Six generator tests compare the hot prefix to the actual recovered W2
  implementation and compare the probe, print, E budget and non-OEM behavior
  with the previous correction.
* The real recovered host executor completes a simulated wire session with
  actions 8/9: 4800 E steps per tool, three brush movements per tool, verified
  PE12 at completion, then starts the existing XY session. Explicit STOP
  exercised. No pad scan, storage write, or Z contact probe in the prep session.
* Five installation/rollback tests for both supported starting states, dry-run,
  mismatched files and failure recovery.
* All 11 isolated runtime/configuration replay groups pass; 926 other recovered
  runtime source files are byte-identical (generated C helper rebuilt). Includes
  actual OLED/Fluidd entry, incomplete retract refusal, and handoff to XY.
* Physical brush contact, Z contact and alignment print have not yet been
  verified on the user's actual W3. Do not equate modeled motor receipts with
  physical brush contact.
