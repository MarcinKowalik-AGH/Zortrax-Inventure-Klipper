# OEM nozzle alignment: wipe immediately before Z contact (W2 recovery)

Base: `b58c5f86a8f23ede98bf53063dcbdc5eb2c74938` (original W2 runtime capsule)
MCU: `RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR-1c63bad76aaf`.

The recovered OEM wizard previously waited for probe temperature at the pad,
measured 2 T0 / 3 T1 samples and only then performed its print purge/wipe.
The operator reported a T1 contact refinement cycle-limit failure following
the T0 pattern. This patch retains the original print order but moves the
probe-temperature wait to the waste bin, adds the existing mechanical wipe
at the existing lower Z clearance, returns through the bin center to the
pad and immediately makes the guarded approach/measure. The normal OEM
print purge/wipe/retractions remain unchanged. No extra extrusion is added
before contact. No second probe batch is added. Only the OEM wizard path is
changed; the non-OEM paths replay identically. No change to probe parameters,
coordinates of the wipe or pad, tool switch, printed lines, temperatures,
MCU or calibration-save controls.

## Validation (software only, 26 Dec 2026)

- Capsule SHA256 independently verified.
- Five planner tests on the exact recovered runtime, including failure of
  either wipe, unchanged commands/budget, sample count and non-OEM path.
- Three installer tests: targeted file replacement, mismatched source refusal,
  rollback on startup failure.
- Original actual-config loader and all 11 R30 offline replay groups passed
  with the corrected runtime. The sole modified snapshot runtime source
  is `klippy/extras/inventure_nozzle_xy.py`.
- Physical printer test is still required; an electrical or mechanical contact
  fault may still cause the unchanged bounded MCU probe to fail.

## Install on the existing recovered host

Finish/cancel the current operation; turn off heater targets and cool both
nozzles below 50 C. If the MCU is still armed, use FIRMWARE_RESTART with
the printer idle, then wait for Ready. Do not start another motion while
installing. The installer finds the active systemd/Moonraker runtime,
requires the exact old file hash, matching MCU and existing UART configuration,
checks the calibration before and after restart, and retains the original
source as backup. It does not update config files, mesh, offsets, menus,
firmware or UART. Run as the normal klipper user with sudo access.

```bash
python3 tools/w2-recovery/alignment-prewipe/apply.py --apply
```

With a clear build tray and bin installed, run the original Fluidd/OLED
alignment wizard (e.g. `INVENTURE_NOZZLE_ALIGNMENT T0_TARGET=230 T1_TARGET=230`
for both loaded PLA nozzles). Review its outcome before saving calibration.
