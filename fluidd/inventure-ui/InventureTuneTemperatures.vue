<template>
  <collapsable-card
    title="Temperatures"
    icon="$temperature"
  >
    <v-simple-table dense>
      <thead><tr><th>Sensor</th><th>Actual</th><th>Target</th></tr></thead>
      <tbody>
        <tr
          v-for="row in temperatures"
          :key="row.name"
        >
          <th scope="row">
            {{ row.name }}
          </th>
          <td>{{ temperatureText(row.actual) }}</td>
          <td>{{ temperatureText(row.target) }}</td>
        </tr>
      </tbody>
    </v-simple-table>
  </collapsable-card>
</template>

<script lang="ts">
import { Component, Mixins } from 'vue-property-decorator'
import StateMixin from '@/mixins/state'
import { temperatureText, type Temperature } from '@/util/inventure-tune'

@Component
export default class InventureTuneTemperatures extends Mixins(StateMixin) {
  temperatureText = temperatureText

  get temperatures () {
    const printer = this.$typedState.printer.printer
    const native = printer.inventure_pad_mesh?.tune?.service?.nozzles
    const chamber = printer['inventure_chamber chamber']
    const temperature = (name: string, actual?: number | null, target?: number | null) => ({
      name, actual: actual ?? null, target: target ?? null
    })
    const nozzle = (name: string, service: Temperature | undefined, heater: Klipper.ExtruderState | undefined) => service
      ? temperature(name, service.actual, service.target)
      : temperature(name, heater?.temperature, heater?.target)
    return [
      nozzle('T0', native?.[0], printer.extruder),
      nozzle('T1', native?.[1], printer.extruder1),
      temperature('Chamber left', chamber?.left, chamber?.zone_targets?.[0]),
      temperature('Chamber right', chamber?.right, chamber?.zone_targets?.[1]),
      temperature('Chamber center', chamber?.temperature)
    ]
  }
}
</script>
