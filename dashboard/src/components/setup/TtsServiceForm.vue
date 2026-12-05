<template>
  <v-row dense>
    <v-col cols="12" sm="6">
      <v-text-field
        v-model="form.display_name"
        label="Display name"
        variant="outlined"
        density="compact"
        @update:model-value="onDisplayName"
      />
    </v-col>
    <v-col cols="12" sm="6">
      <v-text-field
        v-model="form.id"
        label="Service ID（引用键，自动生成）"
        variant="outlined"
        density="compact"
        @update:model-value="idAuto = !String($event ?? '').trim()"
      />
    </v-col>
    <v-col cols="12" sm="6">
      <v-text-field
        v-model="form.azure_tts_region"
        label="Azure region（如 eastasia）"
        variant="outlined"
        density="compact"
      />
    </v-col>
    <v-col cols="12" sm="6">
      <v-text-field
        v-model="form.azure_tts_key"
        label="Azure subscription key"
        :type="form.showKey ? 'text' : 'password'"
        :append-icon="form.showKey ? 'mdi-eye-off' : 'mdi-eye'"
        variant="outlined"
        density="compact"
        @click:append="form.showKey = !form.showKey"
      />
    </v-col>
    <v-col cols="12" sm="4">
      <v-text-field
        v-model.number="form.timeout"
        label="Timeout (s)"
        type="number"
        step="any"
        variant="outlined"
        density="compact"
      />
    </v-col>
  </v-row>
</template>

<script lang="ts" setup>
import { ref } from 'vue'

/** 向导内的 azure TTS 服务表单。 */
const props = defineProps<{
  form: Record<string, any>
  makeId?: (name: string) => string
}>()

const idAuto = ref(!props.form.id)

function onDisplayName(value: unknown): void {
  const name = String(value ?? '')
  if (!idAuto.value || !props.makeId) return
  props.form.id = name.trim() ? props.makeId(name) : ''
}
</script>
