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

export interface NozzleSetup {
  x: string
  y: string
  z: string
  temperature: string
  retraction: string
}

export function padStart (setup: NozzleSetup[], loaded: boolean): string | null {
  const command = ['INVENTURE_PAD_CALIBRATE ACTION=START MODE=FULL SCAN=SWEEP',
    loaded ? 'PREP=RETRACT' : 'PREP=EMPTY', 'ACK=PAD_GEOMETRY_MEASURED']
  for (const [index, nozzle] of setup.entries()) {
    const fields: Array<[string, string, number, number]> = [
      ['PAD_X', nozzle.x, -50, 250], ['PAD_Y', nozzle.y, -50, 250], ['Z_MAX', nozzle.z, 21, 150]
    ]
    if (loaded) fields.push(['TARGET', nozzle.temperature, 170, 310], ['RETRACT_MM', nozzle.retraction, 0.1, 100])
    for (const [name, raw, min, max] of fields) {
      if (!/^-?(?:\d+(?:[.,]\d+)?|[.,]\d+)$/.test(raw.trim())) return null
      const value = Number(raw.trim().replace(',', '.'))
      if (!Number.isFinite(value) || value < min || value > max) return null
      command.push(`T${index}_${name}=${value}`)
    }
  }
  return command.join(' ')
}

export function padSave (runId: string | null): string | null {
  return runId && /^[a-f0-9]{32}$/.test(runId)
    ? `INVENTURE_PAD_CALIBRATE ACTION=SAVE RUN_ID=${runId} ACK=PAD_RESULT_REVIEWED`
    : null
}
