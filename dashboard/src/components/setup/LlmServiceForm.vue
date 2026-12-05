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
    <v-col cols="12">
      <v-text-field
        v-model="form.api_base_url"
        label="API base URL（如 https://api.example.com/v1）"
        variant="outlined"
        density="compact"
      />
    </v-col>
    <v-col cols="12" sm="7">
      <v-text-field
        v-model="form.api_key"
        label="API key"
        :type="form.showKey ? 'text' : 'password'"
        :append-icon="form.showKey ? 'mdi-eye-off' : 'mdi-eye'"
        variant="outlined"
        density="compact"
        @click:append="form.showKey = !form.showKey"
      />
    </v-col>
    <v-col cols="12" sm="5">
      <v-text-field
        v-model="form.api_model_name"
        label="API model name"
        variant="outlined"
        density="compact"
      />
    </v-col>
    <v-col cols="12">
      <v-textarea
        v-model="form.extraRaw"
        label='Extra body（JSON，可选；如 {"thinking": {"type": "disabled"}}）'
        variant="outlined"
        density="compact"
        rows="2"
        auto-grow
        class="font-mono"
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

/** 向导内的 LLM 服务表单（字段与 Services 卡一致；id 由 display_name 自动生成）。 */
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

<style scoped>
.font-mono {
  font-family: 'Monaco', 'Menlo', 'Ubuntu Mono', monospace;
}
</style>
