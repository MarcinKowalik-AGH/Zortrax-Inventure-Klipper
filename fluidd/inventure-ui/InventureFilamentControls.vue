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
      <div class="text-subtitle-2 mb-1">
        {{ tool }}
      </div>
      <div
        v-for="source in sources"
        :key="source.value"
        class="inventure-filament-row"
      >
        <div>
          <div>{{ source.label }}</div>
          <div
            v-if="source.value === 'CASSETTE' && cassetteStatus[tool]"
            class="inventure-cassette-status"
          >
            {{ cassetteStatus[tool] }}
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
    </div>
  </section>
</template>

<script lang="ts">
import { Component, Mixins } from 'vue-property-decorator'
import StateMixin from '@/mixins/state'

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

  get cassetteStatus (): Partial<Record<'T0' | 'T1', string>> {
    const rfid = this.$typedState.printer.printer.inventure_rfid
    const labels: Partial<Record<'T0' | 'T1', string>> = {}
    if (!this.klippyReady || !rfid?.enabled) return labels

    for (const channel of rfid.channels) {
      if (channel.tool !== 'T0' && channel.tool !== 'T1') continue
      const material = channel.ready && channel.tag?.material
      if (material) labels[channel.tool] = material
      else if (channel.error?.code === 'NO_TAG') labels[channel.tool] = 'No tag detected'
      else if (channel.error) labels[channel.tool] = 'RFID unavailable'
      else if (channel.busy) labels[channel.tool] = 'Reading RFID…'
      else labels[channel.tool] = 'Waiting for RFID'
    }
    return labels
  }

  get controlsDisabled (): boolean {
    const print = this.$typedState.printer.printer.print_stats?.state
    const parkedService = print === 'paused' &&
      !!this.$typedGetters['printer/getAvailableCommands'].INVENTURE_PAUSE_MATERIAL
    return !this.klippyReady || print === 'printing' ||
      (!parkedService && (this.printerBusy || print === 'paused')) ||
      this.hasWait('inventureToolMaterial')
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

.inventure-cassette-status {
  font-size: 0.75rem;
  line-height: 1.2;
  overflow-wrap: anywhere;
}
</style>
