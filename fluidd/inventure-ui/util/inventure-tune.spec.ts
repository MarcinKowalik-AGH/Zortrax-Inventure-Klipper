import { describe, expect, it } from 'vitest'
import { liveHeadXY, temperatureText, type TuneStatus } from './inventure-tune'

describe('Inventure Tune telemetry', () => {
  it('uses only referenced Klipper XY with valid coordinates', () => {
    expect(liveHeadXY('xy', [10, 20, 30])).toEqual([10, 20])
    expect(liveHeadXY('x', [10, 20, 30])).toBeNull()
    expect(liveHeadXY('xyz', [NaN, 20, 30])).toBeNull()
  })

  it('uses SERVICE coordinates before considering Klipper motion', () => {
    const tune: TuneStatus = { pads: [], next_pad: null, service: { head_xy: [40, 50], nozzles: null, limits_xy: null } }
    expect(liveHeadXY('', undefined, tune)).toEqual([40, 50])
    expect(liveHeadXY('xyz', [1, 2, 3], { ...tune, service: { head_xy: null, nozzles: null, limits_xy: null } })).toBeNull()
  })

  it('preserves a zero target and distinguishes an unavailable reading', () => {
    expect(temperatureText(0)).toBe('0.0 °C')
    expect(temperatureText(198.123)).toBe('198.1 °C')
    expect(temperatureText(null)).toBe('—')
  })
})
