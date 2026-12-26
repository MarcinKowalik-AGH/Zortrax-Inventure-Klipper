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

## 2026-12-26 field follow-up: OFF to SERVICE handoff

The physical W3 reported "Nozzle Z test owns the actuators; use INVENTURE STOP".
The old wire fixture incorrectly left the MCU in SERVICE after PAD STOP.
The matching MCU's control_stop_all explicitly sets OFF when a PAD session
was active. Reproduced the exact field error by restoring that behavior in
the wire model. The correction retains the parent nozzle-Z owner, allows
exactly one verified, owned SERVICE request under the serial query mutex,
and never permits native mode or arbitrary actuator requests through that
exception. Operator STOP invalidates the queued request; MCU refusal leaves
the procedure stopped. The new XY owner starts with action 11 and reaches
its first Z measurement request after the original wipe and heat wait.

The installer also accepts the exact previously installed b9816bb218f434b24a9b38daa9b9a1185cee6bcb
correction. For that upgrade it changes only the host-side inventure_mcu.py;
the XY procedure file, its motion, temperatures and extrusion budget are
byte-identical. Six installer tests, six generator tests, three corrected
wire-executor tests, and all 11 isolated runtime replay groups pass. These
are software/model results, not a physical W3 calibration acceptance.

## 2026-12-26 field follow-up: fresh ADC timestamp

Physical W3 stopped at XYZ_HEAT with "T0 ADC is stale at dual nozzle heat
start", 35.8/34.8 C, no E sent, no cleaning, and valid temperature in the
terminal report. The tray/bin serial read can dispatch fresh ADC samples
whose receive time is newer than the _factory_action entry clock. The old
clock falsely classifies those samples as stale. Injected the race during
both OEM heat starts in the actual recovered host executor to reproduce
the abort. The only runtime change from 39a29bebf9445eef244e8751e7b8c27f5e929365
is reading the reactor clock after the tray/bin UART query. The 1-second
freshness rule and all temperature/door/tray/fault checks remain unchanged.

Six wire-model tests pass, including truly stale ADC stopping before heater
power or extrusion, and the complete two-tool sequence with concurrent ADC
arrival at both heat starts: both hot retracts, wipes, the OFF/SERVICE
handoff, T0/T1 Z samples (2/3), all 56 printed segments, e-step budget,
PE12 bottom return and line-selection state. The contact results and
thermal response are simulated, not evidence of physical contact or a
successful physical print. Seven installer tests, six generator tests and
all 11 full recovered-runtime replay groups pass. Upgrading from either
preceding hot-preparation correction changes only the host module
inventure_mcu.py. No changed printer parameters or stored calibration.
