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
          @click="toggleSetup"
        >
          {{ setupOpen ? 'Close setup' : 'Set up FULL calibration' }}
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
        v-if="setupOpen && !calibration.busy"
        @submit.prevent="startPad"
      >
        <p>Enter the checked contact point and the Z ceiling above PE12 for each nozzle. Use the same clean contact pad for both tools.</p>
        <v-switch
          v-model="loaded"
          dense
          hide-details
          label="Filament loaded in the nozzles"
        />
        <fieldset
          v-for="(row, index) in setup"
          :key="index"
          class="tune-offset-setup mb-3"
        >
          <legend>T{{ index }}</legend>
          <div class="tune-offset-fields">
            <v-text-field
              v-model="row.x"
              dense
              hide-details
              inputmode="decimal"
              :label="`T${index} pad X (mm)`"
            />
            <v-text-field
              v-model="row.y"
              dense
              hide-details
              inputmode="decimal"
              :label="`T${index} pad Y (mm)`"
            />
            <v-text-field
              v-model="row.z"
              dense
              hide-details
              inputmode="decimal"
              :label="`T${index} Z ceiling (mm)`"
            />
            <template v-if="loaded">
              <v-text-field
                v-model="row.temperature"
                dense
                hide-details
                inputmode="decimal"
                :label="`T${index} retraction temperature (°C)`"
              />
              <v-text-field
                v-model="row.retraction"
                dense
                hide-details
                inputmode="decimal"
                :label="`T${index} retraction (mm)`"
              />
            </template>
          </div>
        </fieldset>
        <app-btn
          small
          type="submit"
          :disabled="!canChange || !startCommand"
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
import { padSave, padStart, type NozzleOffsetsStatus, type NozzleSetup, type OffsetSource } from '@/util/inventure-nozzle-offsets'

const emptySetup = (): NozzleSetup => ({ x: '', y: '', z: '', temperature: '', retraction: '' })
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
  setup = [emptySetup(), emptySetup()]
  setupOpen = false
  loaded = true

  get status () { return this.$typedState.printer.printer.inventure_nozzle_offsets }
  get calibration () { return this.status?.calibration ?? idle }
  get pad () { return this.calibration.pad }
  get xyActive () { return ['printing', 'select'].includes(this.calibration.xy.phase) }
  get startCommand () { return padStart(this.setup, this.loaded) }

  get canChange () {
    return this.klippyReady && !this.printerBusy && !!this.status?.mcu_abi && !this.status.pending && !this.calibration.busy
  }

  xyz (values: number[]) { return values.map((value, i) => `${'XYZ'[i]} ${value.toFixed(3)}`).join(' / ') + ' mm' }
  caption (value: string) { return value.replaceAll('_', ' ') }
  sourceLabel (source: OffsetSource | null) { return source === 'OEM' ? 'OEM XY + PAD Z' : source ?? '—' }

  toggleSetup () {
    const geometry = this.calibration.geometry
    if (!this.setupOpen && geometry && this.setup.every(row => !row.x && !row.y && !row.z)) {
      this.setup = geometry.map(([x, y, z]) => ({ ...emptySetup(), x: String(x), y: String(y), z: z === null ? '' : String(z) }))
    }
    this.setupOpen = !this.setupOpen
  }

  async startPad () {
    const command = this.startCommand
    if (!this.canChange || !command) return
    const filament = this.loaded ? 'Check both temperatures and retraction distances.' : 'Confirm both nozzles are empty.'
    const accepted = await this.$confirm(`Check the tray, contact points and both Z ceilings. ${filament}`, { title: 'Start FULL pad calibration?' })
    if (accepted && this.canChange && this.startCommand === command) this.sendGcode(command)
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

<style scoped>
.tune-offset-setup { border: 0; padding: 0; min-width: 0; }
.tune-offset-fields { display: grid; column-gap: 12px; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); }
</style>
