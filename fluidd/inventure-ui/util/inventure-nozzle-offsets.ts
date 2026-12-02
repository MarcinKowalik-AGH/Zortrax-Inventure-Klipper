export type OffsetSource = 'PAD' | 'OEM'
type Vector = [number, number, number]

export interface NozzleOffsetsStatus {
  mcu_abi: number
  source: OffsetSource | null
  revision: number
  t1_carriage_mm: Vector | null
  pad_xyz_mm: Vector | null
  oem_xy_residual_mm: [number, number] | null
  pending: boolean
  waiting: string | null
  error: string | null
  calibration: {
    busy: boolean
    geometry: Array<[number, number, number | null]> | null
    pad: {
      run_id: string | null
      mode: string | null
      phase: string
      stage: string | null
      tool: string | null
      error: string | null
      can_stop: boolean
      mcu_save: string | null
      carriage_mm: Vector | null
      t0_repeat_mm: { X: number; Y: number; Z: number } | null
    }
    xy: { phase: string; error: string | null }
  }
}

// Reproduce the accepted R23 FULL sequence for the documented reference tray.
export const fullPadStart = 'INVENTURE_PAD_CALIBRATE ACTION=START MODE=FULL SCAN=SWEEP PREP=EMPTY ' +
  'ACK=PAD_GEOMETRY_MEASURED T0_PAD_X=81.70 T0_PAD_Y=68.20 T1_PAD_X=70.80 T1_PAD_Y=68.70 ' +
  'T0_Z_MAX=139.50 T1_Z_MAX=137.95 Z_CLEARANCE_MM=1 EDGE_TOLERANCE_MM=0.1 PROCEDURE_TIMEOUT=3600'

export function padSave (runId: string | null): string | null {
  return runId && /^[a-f0-9]{32}$/.test(runId)
    ? `INVENTURE_PAD_CALIBRATE ACTION=SAVE RUN_ID=${runId} ACK=PAD_RESULT_REVIEWED`
    : null
}
