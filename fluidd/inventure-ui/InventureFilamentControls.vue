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
        class="inventure-filament-entry"
      >
        <div class="inventure-filament-row">
          <div>{{ source.label }}</div>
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
          v-if="source.value === 'CASSETTE'"
          class="inventure-cassette-status inventure-filament-details"
        >
          <div :title="cassetteStatus(tool)">
            <span v-if="cassetteStatus(tool)" class="inventure-cassette-name">{{ cassetteStatus(tool) }}</span>
          </div>
          <div :title="cassetteDetails(tool)">
            {{ cassetteDetails(tool) }}
          </div>
        </div>
      </div>
      <div class="inventure-loaded-material inventure-filament-details mt-2">
        <div :title="loadedLabel(tool)">{{ loadedLabel(tool) }}</div>
        <div :title="loadedDetails(tool)">{{ loadedDetails(tool) }}</div>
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
    if (channel?.display) return channel.display.tag
    return channel?.ready ? channel.tag : null
  }

  cassetteError (tool: Tool): string | null | undefined {
    const channel = this.channels[tool]
    return channel?.display ? channel.display.error : channel?.error?.code
  }

  lastLoadedTag (tool: Tool): TagDetails | null | undefined {
    if (this.cassetteError(tool) || this.filamentAtInlet(tool) !== true) return null
    return this.loadedMaterial(tool)
  }

  cassetteStatus (tool: Tool): string {
    if (!this.channels[tool]) return ''
    const material = this.cassetteTag(tool)?.material
    if (material) return material
    const error = this.cassetteError(tool)
    if (error === 'NO_TAG') return 'No tag detected'
    if (error) return 'RFID unavailable'
    const lastMaterial = this.lastLoadedTag(tool)?.material
    return lastMaterial ? `Last RFID read: ${lastMaterial}` : 'Waiting for RFID'
  }

  cassetteDetails (tool: Tool): string {
    const tag = this.cassetteTag(tool)
    if (!tag) return this.tagDetails(this.lastLoadedTag(tool), true)
    return this.tagDetails(tag, this.channels[tool]?.display?.tag_current === false)
  }

  filamentAtInlet (tool: Tool): boolean | null | undefined {
    const channel = this.channels[tool]
    return channel?.display ? channel.display.filament_at_inlet : channel?.filament_at_inlet
  }

  loadedMaterial (tool: Tool): TagDetails | null | undefined {
    const channel = this.channels[tool]
    return channel?.display ? channel.display.loaded_material : channel?.loaded_material
  }

  loadedLabel (tool: Tool): string {
    if (this.filamentAtInlet(tool) !== true) return ''
    const material = this.loadedMaterial(tool)
    return material ? `Loaded material: ${material.material}` : 'Material at inlet: Unknown'
  }

  loadedDetails (tool: Tool): string {
    const material = this.loadedMaterial(tool)
    const cassette = this.cassetteTag(tool) ?? this.lastLoadedTag(tool)
    if (!material || cassette?.identity_sha256 === material.identity_sha256) return ''
    return this.tagDetails(material, true)
  }

  inletStatus (tool: Tool): string {
    if (!this.channels[tool]) return ''
    const inlet = this.filamentAtInlet(tool)
    if (inlet === false) return 'Inlet empty'
    if (inlet !== true) return 'Inlet status unavailable'
    return this.loadedMaterial(tool) ? 'Loaded' : 'Filament at inlet'
  }

  tagDetails (tag: TagDetails | null | undefined, previous = false): string {
    if (!tag) return ''
    const text = []
    if (tag.color) text.push(tag.color)
    if (tag.uid) text.push(`RFID ${tag.uid.toUpperCase()}`)
    if (typeof tag.effective_remaining_mm === 'number') {
      const length = (Math.max(0, tag.effective_remaining_mm) / 1000).toFixed(2)
      text.push(`${length} m ${previous && tag.stock_state !== 'pending' ? 'last known' : 'remaining'}`)
    } else if (tag.stock_state) {
      text.push('Stock unavailable')
    } else if (typeof tag.remaining_mm === 'number') {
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

.inventure-filament-entry + .inventure-filament-entry {
  margin-top: 4px;
}

.inventure-filament-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
}

.inventure-filament-details,
.inventure-inlet-status {
  font-size: 0.75rem;
  line-height: 1.2;
}

.inventure-filament-details {
  display: grid;
  grid-template-rows: repeat(2, 1.2em);
  min-width: 0;
}

.inventure-filament-details > div,
.inventure-inlet-status {
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
