<template>
  <collapsable-card
    title="Toolhead position"
    icon="$bedMesh"
  >
    <v-card-text v-if="bounds">
      <svg
        :viewBox="viewBox"
        role="img"
        aria-label="Inventure XY travel and five contact pads"
        class="inventure-tune-map"
      >
        <rect
          :x="bounds.left"
          :y="bounds.bottom"
          :width="bounds.width"
          :height="bounds.height"
          class="travel"
        />
        <text
          :x="bounds.left + bounds.width"
          :y="bounds.bottom + bounds.height + 8"
          text-anchor="end"
        >X →</text>
        <text
          :x="bounds.left - 2"
          :y="bounds.bottom + 5"
          text-anchor="end"
        >Y ↑</text>
        <g
          v-for="(pad, index) in pads"
          :key="index"
        >
          <title>{{ names[index] }}{{ pad.height === null ? '' : `, ${pad.height.toFixed(3)} mm` }}</title>
          <circle
            :cx="pad.xy[0]"
            :cy="screenY(pad.xy[1])"
            r="3"
            class="contact"
            :class="{ measured: pad.height !== null }"
          />
          <circle
            v-if="index === activePad"
            :cx="pad.xy[0]"
            :cy="screenY(pad.xy[1])"
            r="5"
            class="next-pad"
          />
        </g>
        <circle
          v-if="visibleHead"
          :cx="visibleHead[0]"
          :cy="screenY(visibleHead[1])"
          r="2.4"
          class="toolhead"
        />
      </svg>
      <div class="mt-2 text--primary">
        <template v-if="head">
          X {{ head[0].toFixed(2) }} mm · Y {{ head[1].toFixed(2) }} mm
        </template>
        <template v-else>
          Waiting for a valid XY reference.
        </template>
        <span v-if="activePad !== null"> · Next contact: {{ names[activePad] }}</span>
      </div>
    </v-card-text>
  </collapsable-card>
</template>

<script lang="ts">
import { Component, Mixins } from 'vue-property-decorator'
import StateMixin from '@/mixins/state'
import { liveHeadXY } from '@/util/inventure-tune'

@Component
export default class InventureTuneMap extends Mixins(StateMixin) {
  names = ['Front right', 'Front left', 'Center', 'Rear right', 'Rear left']

  get mesh () { return this.$typedState.printer.printer.inventure_pad_mesh }
  get pads () { return this.mesh?.tune?.pads ?? this.mesh?.points ?? [] }
  get activePad () { return this.mesh?.tune?.next_pad ?? null }

  get bounds () {
    const { axis_minimum: [left, bottom], axis_maximum: [right, top] } = this.$typedState.printer.printer.toolhead
    return [left, bottom, right, top].every(Number.isFinite) && right > left && top > bottom
      ? { left, bottom, right, top, width: right - left, height: top - bottom }
      : null
  }

  get viewBox () {
    const e = this.extent
    return e ? `${e.left - 15} ${this.screenY(e.top) - 5} ${e.right - e.left + 20} ${e.top - e.bottom + 17}` : ''
  }

  get extent () {
    const b = this.bounds
    const limits = this.mesh?.tune?.service?.limits_xy
    if (!b || !limits || !limits.every(Number.isFinite)) return b
    return {
      left: Math.min(b.left, limits[0]),
      bottom: Math.min(b.bottom, limits[1]),
      right: Math.max(b.right, limits[2]),
      top: Math.max(b.top, limits[3])
    }
  }

  get head () {
    const printer = this.$typedState.printer.printer
    if (this.mesh?.busy && !this.mesh.tune?.service) return null
    return liveHeadXY(printer.toolhead.homed_axes, printer.motion_report?.live_position, this.mesh?.tune)
  }

  get visibleHead () {
    const b = this.extent
    const h = this.head
    return b && h && h[0] >= b.left && h[0] <= b.right && h[1] >= b.bottom && h[1] <= b.top ? h : null
  }

  screenY (machineY: number) {
    const b = this.bounds
    return b ? b.bottom + b.top - machineY : machineY
  }
}
</script>

<style scoped>
.inventure-tune-map { display: block; width: 100%; max-height: 460px; background: #141b23; border-radius: 4px; }
text { fill: #c9d3df; font: 5px sans-serif; }
.travel { fill: #19222c; stroke: #798797; stroke-width: .5; }
.contact { fill: #8294a8; stroke: #141b23; stroke-width: .5; }
.measured { fill: #65e79b; }
.next-pad { fill: none; stroke: #ffbd59; stroke-width: 1; }
.toolhead { fill: #49c8ff; stroke: #fff; stroke-width: .7; transition: cx 180ms linear, cy 180ms linear; }
@media (prefers-reduced-motion: reduce) { .toolhead { transition: none; } }
</style>
