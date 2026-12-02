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

type Field = [keyof NozzleSetup, string, string, number, number]

const geometry: Field[] = [
  ['x', 'PAD_X', 'pad X (mm)', -50, 250],
  ['y', 'PAD_Y', 'pad Y (mm)', -50, 250],
  ['z', 'Z_MAX', 'Z ceiling (mm)', 21, 150]
]
const retraction: Field[] = [
  ['temperature', 'TARGET', 'retraction temp. (°C)', 170, 310],
  ['retraction', 'RETRACT_MM', 'retraction (mm)', 0.1, 100]
]

export function nozzleFields (loaded: boolean | null) {
  return loaded ? [...geometry, ...retraction] : geometry
}

export function padSetup (setup: NozzleSetup[], loaded: boolean | null) {
  const command = ['INVENTURE_PAD_CALIBRATE ACTION=START MODE=FULL SCAN=SWEEP',
    loaded ? 'PREP=RETRACT' : 'PREP=EMPTY', 'ACK=PAD_GEOMETRY_MEASURED']
  const errors = setup.map((nozzle, index) => {
    const invalid: Partial<Record<keyof NozzleSetup, string>> = {}
    for (const [key, name, , min, max] of nozzleFields(loaded)) {
      const raw = nozzle[key].trim()
      const value = /^-?(?:\d+(?:[.,]\d+)?|[.,]\d+)$/.test(raw) ? Number(raw.replace(',', '.')) : NaN
      if (!raw) invalid[key] = 'Required'
      else if (!Number.isFinite(value) || value < min || value > max) invalid[key] = `${min} to ${max}`
      else command.push(`T${index}_${name}=${value}`)
    }
    return invalid
  })
  return { errors, command: loaded !== null && errors.every(fields => !Object.keys(fields).length) ? command.join(' ') : null }
}

export function padSave (runId: string | null): string | null {
  return runId && /^[a-f0-9]{32}$/.test(runId)
    ? `INVENTURE_PAD_CALIBRATE ACTION=SAVE RUN_ID=${runId} ACK=PAD_RESULT_REVIEWED`
    : null
}
