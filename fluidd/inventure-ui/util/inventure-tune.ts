export type XY = [number, number]

export interface Temperature {
  actual: number | null
  target: number | null
}

export interface TuneStatus {
  pads: Array<{ xy: XY; height: number | null }>
  next_pad: number | null
  service: { head_xy: XY | null; nozzles: [Temperature, Temperature] | null; limits_xy: [number, number, number, number] | null } | null
}

export function liveHeadXY (homed: string, position: readonly number[] | undefined, tune?: TuneStatus): XY | null {
  // SERVICE owns the machine reference while Klipper's position can be stale.
  const xy = tune?.service ? tune.service.head_xy : homed.includes('x') && homed.includes('y') ? position : null
  return xy && xy.length >= 2 && Number.isFinite(xy[0]) && Number.isFinite(xy[1]) ? [xy[0], xy[1]] : null
}

export function temperatureText (value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? '—' : `${value.toFixed(1)} °C`
}
