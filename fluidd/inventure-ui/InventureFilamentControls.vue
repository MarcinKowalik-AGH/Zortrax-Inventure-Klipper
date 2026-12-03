<template>
  <section
    aria-label="Inventure filament"
    class="inventure-filament-controls mb-4"
  >
    <div
      v-for="tool in tools"
      :key="tool"
      role="group"
      :aria-label="tool"
      class="inventure-filament-tool pa-2"
    >
      <div class="inventure-filament-heading text-subtitle-2 mb-1">
        <app-btn
          :aria-label="`Select nozzle ${tool}`"
          :disabled="nozzleSelectionDisabled"
          class="px-2"
          min-width="0"
          small
          @click="selectNozzle(tool)"
        >
          Select {{ tool }}
        </app-btn>
        <span
          v-if="inletStatus(tool)"
          class="inventure-inlet-status"
        >{{ inletStatus(tool) }}</span>
      </div>
      <div
        v-for="source in sources"
        :key="source.value"
        class="inventure-filament-row"
      >
        <div>
          <div>{{ source.label }}</div>
          <div
            v-if="source.value === 'CASSETTE' && cassetteStatus(tool)"
            class="inventure-cassette-status"
          >
            <div class="inventure-cassette-name">{{ cassetteStatus(tool) }}</div>
            <div>{{ tagDetails(cassetteTag(tool)) }}</div>
          </div>
        </div>
        <app-btn
          v-for="action in actions"
          :key="action.value"
          :aria-label="`${tool} ${source.label} ${action.label}`"
          :disabled="controlsDisabled"
          class="px-2"
          min-width="0"
          small
          @click="openService(tool, source.value, action.value)"
        >
          {{ action.label }}
        </app-btn>
      </div>
      <div
        v-if="channels[tool]?.filament_at_inlet"
        class="inventure-loaded-material mt-2"
      >
        <template v-if="channels[tool]?.loaded_material">
          <div>Loaded material: {{ channels[tool]?.loaded_material?.material }}</div>
          <div v-if="cassetteTag(tool)?.identity_sha256 !== channels[tool]?.loaded_material?.identity_sha256">
            {{ tagDetails(channels[tool]?.loaded_material, true) }}
          </div>
        </template>
        <div v-else>Material at inlet: Unknown</div>
      </div>
    </div>
  </section>
</template>

<script lang="ts">
import { Component, Mixins } from 'vue-property-decorator'
import StateMixin from '@/mixins/state'

type Tool = 'T0' | 'T1'
type CassetteChannel = NonNullable<Klipper.PrinterState['inventure_rfid']>['channels'][number]
type TagDetails = NonNullable<CassetteChannel['tag']>

@Component({})
export default class InventureFilamentControls extends Mixins(StateMixin) {
  readonly tools = ['T0', 'T1'] as const
  readonly sources = [
    { value: 'CASSETTE', label: 'Cassette' },
    { value: 'EXTERNAL', label: 'Manual spool' }
  ] as const

  readonly actions = [
    { value: 'LOAD', label: 'Load' },
    { value: 'UNLOAD', label: 'Unload' }
  ] as const

  get channels (): Partial<Record<Tool, CassetteChannel>> {
    const rfid = this.$typedState.printer.printer.inventure_rfid
    const channels: Partial<Record<Tool, CassetteChannel>> = {}
    if (this.klippyReady && rfid?.enabled) {
      for (const channel of rfid.channels ?? []) {
        if (channel.tool === 'T0' || channel.tool === 'T1') channels[channel.tool] = channel
      }
    }
    return channels
  }

  cassetteTag (tool: Tool): TagDetails | null {
    const channel = this.channels[tool]
    return channel?.ready ? channel.tag : null
  }

  cassetteStatus (tool: Tool): string {
    const channel = this.channels[tool]
    if (!channel) return ''
    const material = this.cassetteTag(tool)?.material
    if (material) return material
    if (channel.error?.code === 'NO_TAG') return 'No tag detected'
    if (channel.error) return 'RFID unavailable'
    return channel.busy ? 'Reading RFID…' : 'Waiting for RFID'
  }

  inletStatus (tool: Tool): string {
    const channel = this.channels[tool]
    if (!channel) return ''
    if (channel.filament_at_inlet === false) return 'Inlet empty'
    if (channel.filament_at_inlet !== true) return 'Inlet status unavailable'
    return channel.loaded_material ? 'Loaded' : 'Filament at inlet'
  }

  tagDetails (tag: TagDetails | null | undefined, previous = false): string {
    if (!tag) return ''
    const text = []
    if (tag.color) text.push(tag.color)
    if (tag.uid) text.push(`RFID ${tag.uid.toUpperCase()}`)
    if (typeof tag.remaining_mm === 'number') {
      const length = (tag.remaining_mm / 1000).toFixed(1)
      text.push(`${length} m ${previous ? 'last read' : 'on tag'}`)
    }
    return text.join(' · ')
  }

  get controlsDisabled (): boolean {
    const print = this.$typedState.printer.printer.print_stats?.state
    const parkedService = print === 'paused' &&
      !!this.$typedGetters['printer/getAvailableCommands'].INVENTURE_PAUSE_MATERIAL
    return !this.klippyReady || print === 'printing' ||
      (!parkedService && (this.printerBusy || print === 'paused')) ||
      this.hasWait('inventureToolMaterial')
  }

  get nozzleSelectionDisabled (): boolean {
    return this.controlsDisabled || this.$typedState.printer.printer.print_stats?.state === 'paused'
  }

  selectNozzle (tool: Tool) {
    this.sendGcode(`INVENTURE_ZORTRAX OP=OPEN ACTION=select_${tool.toLowerCase()} PROMPT=1`, 'inventureToolMaterial')
  }

  openService (tool: 'T0' | 'T1', source: 'CASSETTE' | 'EXTERNAL', action: 'LOAD' | 'UNLOAD') {
    this.sendGcode(`INVENTURE_TOOL_MATERIAL TOOL=${tool} SOURCE=${source} ACTION=${action}`, 'inventureToolMaterial')
  }
}
</script>

<style scoped>
.inventure-filament-controls {
  display: grid;
  gap: 8px;
  grid-template-columns: repeat(auto-fit, minmax(min(225px, 100%), 1fr));
}

.inventure-filament-tool {
  border: thin solid rgba(128, 128, 128, 0.35);
  border-radius: 4px;
}

.inventure-filament-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  font-size: 0.875rem;
  gap: 4px;
}

.inventure-filament-row + .inventure-filament-row {
  margin-top: 4px;
}

.inventure-filament-heading {
  display: flex;
  justify-content: space-between;
  gap: 4px;
}

.inventure-cassette-status,
.inventure-loaded-material,
.inventure-inlet-status {
  font-size: 0.75rem;
  line-height: 1.2;
  overflow-wrap: anywhere;
}
</style>
