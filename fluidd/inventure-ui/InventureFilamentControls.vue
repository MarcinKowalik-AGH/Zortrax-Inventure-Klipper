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
        <span>{{ source.label }}</span>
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
</style>
