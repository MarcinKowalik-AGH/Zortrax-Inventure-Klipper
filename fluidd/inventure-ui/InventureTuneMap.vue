<template>
  <collapsable-card
    :title="platform ? 'Five-point platform leveling' : 'Five-point contact map'"
    icon="$bedMesh"
  >
    <v-card-text
      v-if="bounds"
      aria-label="Inventure five-point map"
    >
      <div
        v-if="platform"
        role="status"
        class="mb-2"
      >
        {{ platform.phase }}
        <template v-if="platform.depth !== null">
          · Depth {{ platform.depth.toFixed(3) }} mm
        </template>
        <template v-if="platform.deviation !== null">
          · Center deviation {{ platform.deviation.toFixed(3) }} mm
        </template>
      </div>
      <svg
        :viewBox="viewBox"
        role="img"
        aria-label="Inventure XY travel and five contact pads"
        class="inventure-tune-map"
      >
        <rect
          :x="bounds.left"
          :y="bounds.bottom"
          :width="bounds.right - bounds.left"
          :height="bounds.top - bounds.bottom"
          class="contact-layout"
        />
        <g class="map-grid">
          <line
            v-for="x in ticksX"
            :key="`x${x}`"
            :x1="x"
            :x2="x"
            :y1="bounds.bottom"
            :y2="bounds.top"
          />
          <line
            v-for="y in ticksY"
            :key="`y${y}`"
            :x1="bounds.left"
            :x2="bounds.right"
            :y1="screenY(y)"
            :y2="screenY(y)"
          />
        </g>
        <text
          v-for="x in ticksX"
          :key="`label-x${x}`"
          :x="x"
          :y="bounds.top + 6"
          text-anchor="middle"
        >{{ x }}</text>
        <text
          v-for="y in ticksY"
          :key="`label-y${y}`"
          :x="bounds.left - 3"
          :y="screenY(y) + 1.5"
          text-anchor="end"
        >{{ y }}</text>
        <text
          :x="bounds.right"
          :y="bounds.top + 12"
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
          :data-pad="labels[index]"
          :aria-current="index === activePad ? 'step' : undefined"
        >
          <title>{{ names[index] }}{{ pad.height === null ? '' : `, ${pad.height.toFixed(3)} mm` }}</title>
          <rect
            :x="pad.xy[0] - 4"
            :y="screenY(pad.xy[1]) - 4"
            width="8"
            height="8"
            rx="1"
            class="pad-area"
          />
          <circle
            :cx="pad.xy[0]"
            :cy="screenY(pad.xy[1])"
            r="1.8"
            class="contact"
            :class="{ measured: pad.height !== null }"
          />
          <text
            :x="pad.xy[0]"
            :y="screenY(pad.xy[1]) + 10"
            text-anchor="middle"
            class="pad-label"
          >
            {{ labels[index] }}{{ pad.height === null ? '' : ` ${pad.height.toFixed(3)}` }}
          </text>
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
          :style="{ transform: `translate(${visibleHead[0]}px, ${screenY(visibleHead[1])}px)` }"
          :data-x="visibleHead[0]"
          :data-y="screenY(visibleHead[1])"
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
import { platformStatus } from '@/util/inventure-platform'
import { axisTicks, contactBounds, liveHeadXY } from '@/util/inventure-tune'

@Component
export default class InventureTuneMap extends Mixins(StateMixin) {
  names = ['Front right', 'Front left', 'Center', 'Rear right', 'Rear left']
  labels = ['FR', 'FL', 'C', 'RR', 'RL']

  get mesh () { return this.$typedState.printer.printer.inventure_pad_mesh }
  get pads () { return this.mesh?.tune?.pads ?? this.mesh?.points ?? [] }
  get activePad () { return this.mesh?.tune?.next_pad ?? null }

  get platform () {
    const status = platformStatus(this.$typedState.printer.printer)
    return status?.inProgress ? status : null
  }

  get travel () {
    const { axis_minimum: [left, bottom], axis_maximum: [right, top] } = this.$typedState.printer.printer.toolhead
    return [left, bottom, right, top].every(Number.isFinite) && right > left && top > bottom
      ? { left, bottom, right, top }
      : null
  }

  get bounds () {
    const center = this.pads[2]?.xy
    return center && center.every(Number.isFinite) ? contactBounds(center) : this.travel
  }

  get ticksX () { return this.bounds ? axisTicks(this.bounds.left, this.bounds.right) : [] }
  get ticksY () { return this.bounds ? axisTicks(this.bounds.bottom, this.bounds.top) : [] }

  get viewBox () {
    const e = this.extent
    return e ? `${e.left - 15} ${this.screenY(e.top) - 5} ${e.right - e.left + 30} ${e.top - e.bottom + 20}` : ''
  }

  get extent () {
    const b = this.bounds
    const service = this.mesh?.tune?.service?.limits_xy
    const limits = service?.every(Number.isFinite) ? service : null
    const travel = this.travel ?? b
    if (!b || !travel) return b
    return {
      left: Math.min(b.left, limits?.[0] ?? travel.left),
      bottom: Math.min(b.bottom, limits?.[1] ?? travel.bottom),
      right: Math.max(b.right, limits?.[2] ?? travel.right),
      top: Math.max(b.top, limits?.[3] ?? travel.top)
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
.contact-layout { fill: #19222c; stroke: #798797; stroke-width: .5; }
.map-grid { stroke: #344352; stroke-width: .3; }
.pad-area { fill: #244e40; stroke: #70be95; stroke-width: .4; }
.pad-label { fill: #f0f6ff; font: 4px monospace; }
.contact { fill: #8294a8; stroke: #141b23; stroke-width: .5; }
.measured { fill: #65e79b; }
.next-pad { fill: none; stroke: #ffbd59; stroke-width: 1; animation: pad-pulse 1.2s ease-in-out infinite; }
.toolhead { fill: #49c8ff; stroke: #fff; stroke-width: .7; transition: transform 180ms linear; }
@keyframes pad-pulse { 50% { opacity: .35; } }
@media (prefers-reduced-motion: reduce) {
  .next-pad { animation: none; }
  .toolhead { transition: none; }
}
</style>
