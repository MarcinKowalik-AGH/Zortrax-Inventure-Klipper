export type XY = [number, number]

export interface XYBounds {
  left: number
  bottom: number
  right: number
  top: number
}

// OEM contact layout: X=7.5..127.5 and Y=13..118 around (67.5, 65.5).
// Translate its drawing by the measured T0 center, just like the contact points.
export function contactBounds (center: XY): XYBounds {
  return { left: center[0] - 67.5, bottom: center[1] - 65.5, right: center[0] + 67.5, top: center[1] + 65.5 }
}

export function axisTicks (min: number, max: number): number[] {
  const first = Math.ceil(min / 30) * 30
  return Array.from({ length: Math.max(0, Math.floor((max - first) / 30) + 1) }, (_, index) => first + 30 * index)
}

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
