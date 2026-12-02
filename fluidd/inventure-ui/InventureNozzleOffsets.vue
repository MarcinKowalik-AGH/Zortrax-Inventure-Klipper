<template>
  <collapsable-card
    v-if="status"
    title="Nozzle offsets"
    icon="$bedMesh"
  >
    <v-card-text aria-label="Inventure nozzle offsets">
      <div>Active: {{ sourceLabel(status.source) }} · Revision {{ status.revision }}</div>
      <div v-if="status.t1_carriage_mm">
        T1 carriage {{ xyz(status.t1_carriage_mm) }}
      </div>
      <div v-if="status.pad_xyz_mm">
        Stored PAD {{ xyz(status.pad_xyz_mm) }}
      </div>
      <div v-if="status.oem_xy_residual_mm">
        Stored OEM XY correction {{ status.oem_xy_residual_mm.map(value => value.toFixed(3)).join(' / ') }} mm
      </div>
      <div
        v-if="status.pending"
        role="status"
      >
        MCU save pending{{ status.waiting ? ` (${caption(status.waiting)})` : '' }}
      </div>
      <div
        v-if="status.error"
        role="alert"
        class="error--text"
      >
        {{ status.error }}
      </div>

      <div class="d-flex flex-wrap mt-3">
        <app-btn
          small
          class="me-2 mb-2"
          :disabled="!canChange || !status.pad_xyz_mm || status.source === 'PAD'"
          @click="selectSource('PAD')"
        >
          Use PAD
        </app-btn>
        <app-btn
          small
          class="me-2 mb-2"
          :disabled="!canChange || !status.pad_xyz_mm || !status.oem_xy_residual_mm || status.source === 'OEM'"
          @click="selectSource('OEM')"
        >
          Use OEM XY
        </app-btn>
      </div>

      <v-divider class="my-2" />
      <h3 class="text-subtitle-2">
        FULL pad calibration (XYZ)
      </h3>
      <div
        v-if="pad.phase !== 'idle'"
        role="status"
      >
        {{ caption(pad.mode || 'PAD') }} · {{ caption(pad.phase) }}{{ pad.tool ? ` · ${pad.tool}` : '' }}{{ pad.stage ? ` · ${caption(pad.stage)}` : '' }}
      </div>
      <div
        v-if="pad.error"
        role="alert"
        class="error--text"
      >
        {{ pad.error }}
      </div>
      <template v-if="pad.carriage_mm">
        <div>Measured T1 carriage {{ xyz(pad.carriage_mm) }}</div>
        <div v-if="pad.t0_repeat_mm">
          T0 repeat after reselect {{ xyz([pad.t0_repeat_mm.X, pad.t0_repeat_mm.Y, pad.t0_repeat_mm.Z]) }}
        </div>
      </template>
      <div
        v-if="pad.mcu_save === 'verified_on_MCU' && !status.pending"
        role="status"
      >
        Saved and verified on MCU
      </div>

      <div class="d-flex flex-wrap mt-3">
        <app-btn
          small
          class="me-2 mb-2"
          :disabled="!canChange"
          @click="hotSetupOpen = !hotSetupOpen"
        >
          {{ hotSetupOpen ? 'Close hot cleaning setup' : 'FULL with hot cleaning' }}
        </app-btn>
        <app-btn
          small
          class="me-2 mb-2"
          :disabled="!canChange"
          @click="startEmptyPad"
        >
          FULL with empty nozzles
        </app-btn>
        <app-btn
          v-if="pad.phase === 'candidate' && pad.mode === 'FULL'"
          small
          class="me-2 mb-2"
          :disabled="!canChange"
          @click="savePad"
        >
          Review / save PAD
        </app-btn>
        <app-btn
          v-if="pad.can_stop"
          small
          class="mb-2"
          :disabled="!klippyReady"
          @click="stopPad"
        >
          Stop pad calibration
        </app-btn>
        <app-btn
          v-if="pad.phase === 'awaiting_t0_confirmation'"
          small
          class="mb-2"
          :disabled="!klippyReady"
          @click="confirmT0"
        >
          Confirm T0 is selected
        </app-btn>
      </div>

      <form
        v-if="hotSetupOpen && !calibration.busy"
        @submit.prevent="startHotPad"
      >
        <p>Enter the retraction settings for both loaded materials. T0 and T1 retract over the bin and wipe hot, then cool to 100°C for measurement.</p>
        <v-row
          v-for="(tool, index) in hotSettings"
          :key="index"
          dense
        >
          <v-col
            v-for="{ key, label } in hotFields"
            :key="key"
            cols="12"
            sm="6"
          >
            <v-text-field
              v-model="tool[key]"
              dense
              hide-details="auto"
              inputmode="decimal"
              :label="`T${index} ${label}`"
              :error-messages="showHotErrors ? hotSetup.errors[index]?.[key] : undefined"
            />
          </v-col>
        </v-row>
        <app-btn
          small
          type="submit"
          class="mt-2"
          :disabled="!canChange"
        >
          Start FULL calibration
        </app-btn>
      </form>

      <v-divider class="my-3" />
      <h3 class="text-subtitle-2">
        OEM nozzle alignment (XY)
      </h3>
      <div v-if="calibration.xy.phase !== 'idle'">
        {{ caption(calibration.xy.phase) }}
      </div>
      <div
        v-if="calibration.xy.error"
        role="alert"
        class="error--text"
      >
        {{ calibration.xy.error }}
      </div>
      <app-btn
        small
        class="mt-2"
        :disabled="!klippyReady || (!xyActive && !canChange)"
        @click="openAlignment"
      >
        {{ xyActive ? 'Continue XY alignment' : 'Nozzle alignment calibration' }}
      </app-btn>
    </v-card-text>
  </collapsable-card>
</template>

<script lang="ts">
import { Component, Mixins } from 'vue-property-decorator'
import StateMixin from '@/mixins/state'
import { emptyPadStart, hotPadFields, hotPadSetup, padSave, type HotPadSettings, type NozzleOffsetsStatus, type OffsetSource } from '@/util/inventure-nozzle-offsets'
const idle: NozzleOffsetsStatus['calibration'] = {
  busy: false,
  geometry: null,
  pad: {
    run_id: null,
    mode: null,
    phase: 'idle',
    stage: null,
    tool: null,
    error: null,
    can_stop: false,
    mcu_save: null,
    carriage_mm: null,
    t0_repeat_mm: null
  },
  xy: { phase: 'idle', error: null }
}

@Component
export default class InventureNozzleOffsets extends Mixins(StateMixin) {
  hotSetupOpen = false
  showHotErrors = false
  hotFields = hotPadFields
  hotSettings: [HotPadSettings, HotPadSettings] = [
    { temperature: '', distance: '' },
    { temperature: '', distance: '' }
  ]

  get status () { return this.$typedState.printer.printer.inventure_nozzle_offsets }
  get calibration () { return this.status?.calibration ?? idle }
  get pad () { return this.calibration.pad }
  get xyActive () { return ['printing', 'select'].includes(this.calibration.xy.phase) }
  get hotSetup () { return hotPadSetup(this.hotSettings) }

  get canChange () {
    return this.klippyReady && !this.printerBusy && !!this.status?.mcu_abi && !this.status.pending && !this.calibration.busy
  }

  xyz (values: number[]) { return values.map((value, i) => `${'XYZ'[i]} ${value.toFixed(3)}`).join(' / ') + ' mm' }
  caption (value: string) { return value.replaceAll('_', ' ') }
  sourceLabel (source: OffsetSource | null) { return source === 'OEM' ? 'OEM XY + PAD Z' : source ?? '—' }

  startEmptyPad () {
    return this.startPad(emptyPadStart, 'Confirm both nozzles are empty.')
  }

  startHotPad () {
    this.showHotErrors = true
    const command = this.hotSetup.command
    if (!command) return
    const settings = this.hotSettings.map(({ temperature, distance }, tool) =>
      `T${tool} ${temperature.trim()}°C / ${distance.trim()} mm`).join(', ')
    return this.startPad(command, `Confirm both nozzles are loaded for hot retraction and cleaning. ${settings}.`)
  }

  async startPad (command: string, preparation: string) {
    if (!this.canChange) return
    const accepted = await this.$confirm(
      preparation + ' Confirm the tested contact tray and nozzle geometry are fitted. ' +
      'The T0 → T1 → T0 run uses the checked Z ceilings of 139.50 and 137.95 mm from PE12.',
      { title: 'Start FULL pad calibration?' }
    )
    if (accepted && this.canChange) {
      this.sendGcode(command)
      this.hotSetupOpen = false
      this.showHotErrors = false
    }
  }

  async savePad () {
    const runId = this.pad.run_id
    const command = padSave(runId)
    if (!this.canChange || !command || this.pad.phase !== 'candidate' || !this.pad.carriage_mm) return
    const accepted = await this.$confirm(`Save T1 carriage ${this.xyz(this.pad.carriage_mm)} to the MCU?`, { title: 'Save FULL pad result?' })
    if (accepted && this.canChange && this.pad.run_id === runId && this.pad.phase === 'candidate') this.sendGcode(command)
  }

  async selectSource (source: OffsetSource) {
    const status = this.status
    if (!this.canChange || !status?.pad_xyz_mm || source === status.source || (source === 'OEM' && !status.oem_xy_residual_mm)) return
    const revision = status.revision
    const accepted = await this.$confirm(`Use stored ${this.sourceLabel(source)} calibration for T1?`, { title: 'Select nozzle offsets?' })
    if (accepted && this.canChange && this.status?.revision === revision) this.sendGcode(`INVENTURE_NOZZLE_OFFSETS ACTION=SELECT SOURCE=${source}`)
  }

  stopPad () {
    if (this.klippyReady && this.pad.can_stop) this.sendGcode('INVENTURE_PAD_CALIBRATE ACTION=STOP')
  }

  confirmT0 () {
    if (this.klippyReady && this.pad.phase === 'awaiting_t0_confirmation') this.sendGcode('INVENTURE_PAD_CALIBRATE ACTION=CONFIRM_T0')
  }

  openAlignment () {
    if (!this.klippyReady) return
    if (this.xyActive) this.sendGcode('INVENTURE_ZORTRAX OP=OPEN ACTION=current_procedure PROMPT=1')
    else if (this.canChange) this.sendGcode('INVENTURE_ZORTRAX OP=OPEN ACTION=alignment PROMPT=1')
  }
}
</script>
